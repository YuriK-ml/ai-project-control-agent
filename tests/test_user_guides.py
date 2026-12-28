import re
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.applications import Starlette
from starlette.testclient import TestClient
from streamlit.web.server.starlette.starlette_routes import create_app_static_serving_routes
from streamlit.testing.v1 import AppTest

import test_agent_settings as fixtures


ROOT = Path(__file__).resolve().parents[1]


class GuideFilesTest(unittest.TestCase):
    def test_admin_instruction_links_in_both_static_formats(self):
        from pypdf import PdfReader
        for language in ("ru", "en"):
            url = f"https://github.com/YuriK-ml/ai-project-control-agent/blob/main/docs/RAG_UPDATE_GUIDE_{language.upper()}.md"
            guide = (ROOT / "docs" / f"USER_GUIDE_AI_PROJECT_CONTROL_AGENT_{language.upper()}.md").read_text(encoding="utf-8")
            knowledge_section = guide.split("### 3.3.", 1)[1].split("## 4.", 1)[0]
            update_paragraph = next(p for p in knowledge_section.split("\n\n") if "**Построить индекс**" in p or "**Build index**" in p)
            self.assertIn(url, update_paragraph)
            self.assertEqual(guide.count(url), 1)
            self.assertIn(f'href="{url}"', (ROOT / "static" / f"user_guide_{language}.html").read_text(encoding="utf-8"))
            self.assertIn('<u><font color="#12669d">', (ROOT / "static" / f"user_guide_{language}.html").read_text(encoding="utf-8"))
            links = [annotation.get_object().get("/A", {}).get("/URI")
                     for page in PdfReader(ROOT / "static" / f"user_guide_{language}.pdf").pages
                     for annotation in page.get("/Annots", [])]
            self.assertIn(url, links)
            from pypdf.generic import ContentStream
            reader = PdfReader(ROOT / "static" / f"user_guide_{language}.pdf")
            colors = [tuple(float(v) for v in operands) for page in reader.pages
                      for operands, operator in ContentStream(page.get_contents(), reader).operations if operator == b"rg"]
            self.assertTrue(any(all(abs(a-b) < 0.00001 for a,b in zip(color, (18/255,102/255,157/255))) for color in colors))

    def test_both_languages_structure_static_html_and_pdf(self):
        structures = []
        for language in ("RU", "EN"):
            text = (ROOT / "docs" / f"USER_GUIDE_AI_PROJECT_CONTROL_AGENT_{language}.md").read_text(encoding="utf-8")
            structures.append(re.findall(r"^#{2,3} (\d+(?:\.\d+)?)\.", text, re.M))
            html = (ROOT / "static" / f"user_guide_{language.lower()}.html").read_text(encoding="utf-8")
            self.assertIn(f'lang="{language.lower()}"', html)
            self.assertIn(f'user_guide_{language.lower()}.pdf" download', html)
            self.assertTrue((ROOT / "static" / f"user_guide_{language.lower()}.pdf").read_bytes().startswith(b"%PDF"))
        self.assertEqual(structures[0], structures[1])
        self.assertIn("USER_GUIDE_AI_PROJECT_CONTROL_AGENT_RU.md", (ROOT / "docs/USER_GUIDE_AI_PROJECT_CONTROL_AGENT.md").read_text(encoding="utf-8"))

    def test_existing_streamlit_static_routes_serve_html_and_downloadable_pdf(self):
        app = Starlette(routes=create_app_static_serving_routes(str(ROOT / "streamlit_app.py"), None))
        with TestClient(app) as client:
            for language in ("ru", "en"):
                page = client.get(f"/app/static/user_guide_{language}.html")
                self.assertEqual(page.status_code, 200)
                self.assertIn("text/html", page.headers["content-type"])
                pdf = client.get(f"/app/static/user_guide_{language}.pdf")
                self.assertEqual(pdf.status_code, 200)
                self.assertIn("application/pdf", pdf.headers["content-type"])
                self.assertTrue(pdf.content.startswith(b"%PDF"))


class GuideInterfaceTest(unittest.TestCase):
    setUp = fixtures.AgentSettingsInterfaceTest.setUp

    def test_language_link_opens_new_tab_without_resetting_job(self):
        app = AppTest.from_string("import streamlit_app as ui\nui.main()").run()
        app.text_input(key="agent_job_name_new").set_value("Unsaved job").run()
        for language in ("RU", "EN", "RU"):
            app.selectbox(key="ui_language").set_value(language).run()
            self.assertFalse(app.exception)
            links = app.get("link_button")
            self.assertEqual(links[0].proto.url, f"app/static/user_guide_{language.lower()}.html")
            self.assertEqual(app.text_input(key="agent_job_name_new").value, "Unsaved job")
        self.api.assert_not_called()
        self.rag.assert_not_called()
