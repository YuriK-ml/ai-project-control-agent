"""Read-only local audit of DOCX structure for AI Project Control Agent RAG 2."""
from collections import Counter
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET
import re

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'data' / 'documents'
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
CORE = '{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}'
APP = '{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}'
PATTERN = re.compile(r'^\s*(?:\d+(?:\.\d+){0,6}[.)]?|(?:Раздел|Глава|Приложение)\s+\S+)', re.I)
KEYWORDS = ['росатом', 'rosatom', 'атомэнерго', 'госкорпорация', 'корпорация']


def content_text(node):
    return ''.join(t.text or '' for t in node.iter(W+'t'))


def scan_doc(path):
    with ZipFile(path) as z:
        members = z.namelist()
        doc = ET.fromstring(z.read('word/document.xml'))
        pars = doc.findall('.//' + W + 'p')
        tables = doc.findall('.//' + W + 'tbl')
        styles = Counter()
        numbered = []
        styled_headings = []
        nonempty = 0
        for p in pars:
            text = content_text(p).strip()
            if not text:
                continue
            nonempty += 1
            ppr = p.find(W + 'pPr')
            style_el = ppr.find(W+'pStyle') if ppr is not None else None
            style = style_el.get(W+'val') if style_el is not None else 'Normal/none'
            styles[style] += 1
            if re.search(r'(heading|заголов)', style, re.I):
                styled_headings.append(text[:105])
            elif PATTERN.match(text) and len(text) < 160:
                numbered.append(text[:105])
        xml_parts = [(n,z.read(n)) for n in members if n.endswith('.xml') and (n.startswith('word/') or n in ('docProps/core.xml','docProps/app.xml'))]
        all_xml = '\n'.join(data.decode('utf-8','ignore') for _,data in xml_parts).lower()
        # Counting raw XML mentions overcounts revisions: useful only as an alert.
        hits = {term: all_xml.count(term) for term in KEYWORDS if term in all_xml}
        hidden_parts = [n for n in members if n.startswith('word/comments') or n.startswith('word/people') or n.startswith('word/embeddings/')]
        tracked = (all_xml.count('<w:ins') + all_xml.count('<w:del'))
        image_count = len([n for n in members if n.startswith('word/media/')])
        print('\n'+'='*72)
        print('FILE:',path.name)
        print('SIZE:',round(path.stat().st_size/1024,1),'KiB')
        print('PARAGRAPHS:',nonempty,'TABLES:',len(tables),'IMAGES:',image_count)
        print('MOST COMMON STYLES:', ', '.join(f'{k}={v}' for k,v in styles.most_common(12)))
        print('HEADING STYLES:',len(styled_headings),'NUMBERED CANDIDATES:',len(numbered))
        print('HEADINGS (first 12):')
        for h in styled_headings[:12]: print('  -',h)
        print('NUMBERED CANDIDATES (first 8):')
        for h in numbered[:8]:print('  -',h)
        print('KEYWORD HITS in XML (indicative, not full privacy check):',hits or 'none')
        print('COMMENTS / EMBEDDED FILE PARTS:',hidden_parts[:10] or 'none')
        print('TRACKED CHANGE TAGS (indicative):',tracked)
        try:
            if 'docProps/core.xml' in members:
                core = ET.fromstring(z.read('docProps/core.xml'))
                for name in ('creator','lastModifiedBy','keywords','subject'):
                    found = next((el.text for el in core.iter() if el.tag.rsplit('}',1)[-1]==name),None)
                    if found: print('DOC PROPERTY',name,':',str(found)[:100])
        except ET.ParseError:print('Warning: invalid core properties XML')


def main():
    if not DOCS.is_dir():
        print('Directory not found:',DOCS)
        print('Run scripts/rag_docx_audit.py from the ai-project-control-agent checkout.')
        raise SystemExit(1)
    files = sorted(DOCS.glob('*.docx'))
    print('DOCX STRUCTURE AUDIT (read-only):',len(files),'documents')
    for path in files:
        if path.name.startswith('~$'):continue
        try:scan_doc(path)
        except Exception as e:print('ERROR:',path.name,type(e).__name__,str(e))

if __name__ == '__main__':main()
