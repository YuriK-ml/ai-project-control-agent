# Preparing documents and updating the RAG knowledge base

The RAG knowledge base helps the agent and users find corporate regulatory provisions and support findings with source references. It accepts DOCX, text-based PDF without OCR, and already prepared UTF-8 TXT. Sources are first converted into individual TXT files so that text coverage, numbering, tables and anonymisation can be reviewed before submission to the embeddings API. All reviewed TXT files are then used to build a new index collection, which replaces the active index only after a successful build. Document preparation and review therefore come first; index updating is a separate, deliberate operation. The document set is not restricted to a fixed list.

Administrator guide. TXT preparation, delivery and index building are separate operations. Nothing is automatically indexed, staged or uploaded.

## 1. Directory and approved inventory

Use `data/documents/` under the project root. Supported inputs are DOCX, text-based PDF and already reviewed UTF-8 TXT. Discovery is flat, not recursive. Hidden/temporary files and unsupported formats are not indexed. Symbolic links are rejected.

Every source follows one rule: `Document.docx` or `Document.pdf` becomes `Document.txt`, retaining its complete stem. Extension case is irrelevant. Output collisions, including case-only and Unicode-normalisation differences, stop preparation. Rename conflicting sources before proceeding.

Review every source's purpose first. Do not include unrelated or unreviewed documents without approval. Move it out of the directory yourself or pass its exact basename using repeatable `--exclude-source`. Excluding a source does not exclude a pre-existing TXT: review that separately. The script does not infer a document's purpose or automatically remove obsolete standalone TXT.

```powershell
Get-ChildItem data/documents -File | Select-Object Name, Length
git status -sb
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The PDF reader requires `pypdf`. Dependency installation is an explicit virtual-environment operation, not part of routine TXT updates. Source DOCX/PDF files are ignored by Git; still inspect staging before publication.

## 2. Prepare and review TXT

After approving the inventory, run from the project root:

```powershell
.\.venv\Scripts\python.exe scripts/prepare_rag_documents.py
if ($LASTEXITCODE -ne 0) { throw 'Preparation incomplete: do not publish TXT' }
```

Use `--directory <directory>` for another directory. If an unreviewed source remains, use this command instead:

```powershell
.\.venv\Scripts\python.exe scripts/prepare_rag_documents.py --exclude-source "<exact unreviewed source filename.docx>"
```

DOCX retains the existing extraction: body text, tables, numbering, headings and substantive notes, with coverage checks. Word properties, authors, deleted revisions and images are not copied.

PDF uses the separate `scripts/pdf_to_text.py` reader. It extracts the existing text layer only, without OCR or image processing. Image-only, damaged or encrypted PDFs stop preparation. A partially textual PDF with pages yielding no text requires review and blocks publication of the entire new set. Blank pages also require review; they are not automatically assumed harmless.

PDF cannot guarantee reading order, table structure or note semantics. Compare TXT against the source, particularly columns, headings and clause boundaries. Do not expect DOCX-level fidelity or delete substantive provisions to suppress a warning.

Generated TXT receives anonymisation and content auditing. Existing prepared TXT is structurally checked and audited without automatic rewriting. Reports contain filenames, counts, hashes, categories and line numbers, not full normative content. Exit code 0 means successful local publication; 2 means review required without publication; 1 means an error. Heuristics do not prove anonymity: always inspect TXT manually.

All new TXT is validated before replacement. Publication uses the shared lock, temporary backups and `.rag_documents.pending`. Errors restore the previous set; after interruption, the next preparation run recovers first. Indexing refuses to read an unfinished set. Do not manually remove markers or recovery files.

## 3. Migrating old shortened names

The existing DOCX filenames remain unchanged. Their outputs become:

- `1. Кодекс по реализации ИТ-проектов.txt`;
- `2. Порядок ведения ИТ-проектов.txt`.

There are no document-specific naming exceptions in code. An old shortened TXT is retired automatically only when its text matches exactly one newly prepared output, after all checks pass. Ambiguous matches stop the operation.

If a source has changed and the texts differ, explicitly approve the replacement mapping:

```powershell
.\.venv\Scripts\python.exe scripts/prepare_rag_documents.py `
  --replace-txt "Кодекс.txt=1. Кодекс по реализации ИТ-проектов.txt" `
  --replace-txt "Порядок.txt=2. Порядок ведения ИТ-проектов.txt"
if ($LASTEXITCODE -ne 0) { throw 'Migration incomplete' }
```

Append `--exclude-source` to that same command when needed. `--replace-txt OLD=NEW` explicitly permits retirement of OLD after successful preparation of NEW, including updated content. It is an administrator decision, not an identity check. OLD must exist; NEW must be generated in this run. Failure restores old files and removes newly created outputs. Temporary recovery copies are deleted after success: arrange Git recovery or a protected backup beforehand. The existing index keeps its former source names until rebuilt; archived reports are not rewritten.

Inspect the final TXT inventory to prevent old and new copies of one document from being indexed together. Unmatched obsolete TXT is not deleted automatically.

## 4. Review and publish

```powershell
git diff -- data/documents
git status --short -- data/documents
# Stage only explicitly reviewed TXT and approved removals:
git add -- "data/documents/<reviewed filename.txt>"
git diff --cached --check
git diff --cached --name-status
```

Do not use `git add .` or `git add -f`. Do not publish sources, secrets or unreviewed results. Explicitly stage approved old-TXT deletions too. The primary branch is `main`; do not switch over unsaved work.

```powershell
git commit -m "Update reviewed RAG documents"
git push origin main
git rev-parse HEAD
```

Keep the full SHA. Stop on Git rejection; do not use force push or hard reset.

## 5. VPS delivery and backup

Requires the owner's separate permission. Use credentials stored outside documentation: `ssh <administrator>@<VPS>`. The repository belongs to `aihub`; deployment pins an explicit SHA in detached HEAD.

```bash
APP=/home/aihub/projects/ai-project-control-agent
sudo -u aihub git -C "$APP" status --short --branch
OLD_SHA=$(sudo -u aihub git -C "$APP" rev-parse HEAD)
BACKUP=$(mktemp -d /root/rag-update-XXXXXXXX)
chmod 700 "$BACKUP"
printf '%s\n' "$OLD_SHA" > "$BACKUP/previous_commit"
# If an active index exists:
cp "$APP/data/chroma_db/active.json" "$BACKUP/active.json"
sudo -u aihub git -C "$APP" fetch origin main
sudo -u aihub git -C "$APP" show --stat <NEW_SHA>
sudo -u aihub git -C "$APP" switch --detach <NEW_SHA>
```

Stop if unexpected working changes exist. Verify the delivered TXT inventory as well as the SHA. The first PDF-support release requires separately approved dependency installation in `.venv`; later TXT-only updates do not. Do not run server-side preparation against an unreviewed source inventory.

```bash
systemctl restart aiprgctrl.service
systemctl is-active aiprgctrl.service
curl -fsS http://127.0.0.1:8501/_stcore/health
```

Leave Nginx, roles, passwords, jobs, archives, history and timers unchanged. TXT delivery alone does not update the active index.

## 6. Full rebuild and verification

Sign in with role `full`, open Additional → Knowledge base (RAG), and select Build index. All regular reviewed TXT in the directory are read in full. DOCX/PDF is never indexed directly. Excluding a document from the next index requires an approved removal of its TXT from the working set. There is no partial update.

Building uses the paid `text-embedding-3-small` embeddings API, not a generative LLM. Check expected document and chunk counts. Do not rebuild again before quality review: one previous collection is retained, and an older one may be removed by the next build.

The new collection becomes active atomically only after every chunk is stored successfully. Extraction, encoding, embeddings or disk failures preserve the active index. Do not delete ChromaDB or bypass an active `build.lock`.

Test several queries and clause numbers with 3, 5 or 10 results. Compare source names, clauses, context, tables and notes against reviewed TXT. For example, the baseline-plan requirement remains in the Procedure, section 5, Planning, clause 7; its indexed source name becomes the full filename after rebuilding. Search requires query embeddings; an AI consultation is a separate action. Extra Project Agent runs are unnecessary for index checks.

The technical identifier `rag2-structure-v1` remains unchanged for compatibility. The existing structural index can remain active until an authorised rebuild. Indexes with another schema require a complete rebuild.

## 7. Rollback

If quality regresses, do not rebuild again. Restore the saved pointer while its collection still exists:

```bash
cp "$BACKUP/active.json" "$APP/data/chroma_db/active.json.restore"
chown aihub:aihub "$APP/data/chroma_db/active.json.restore"
mv "$APP/data/chroma_db/active.json.restore" "$APP/data/chroma_db/active.json"
sudo -u aihub git -C "$APP" switch --detach "$(cat "$BACKUP/previous_commit")"
systemctl restart aiprgctrl.service
systemctl is-active aiprgctrl.service
curl -fsS http://127.0.0.1:8501/_stcore/health
```

Skip the code switch if code has not changed. If no index existed previously, there is no saved pointer: do not invent one. Restore local uncommitted TXT changes or sources from your protected backup. Removing DOCX in a new commit does not erase it from Git history.
