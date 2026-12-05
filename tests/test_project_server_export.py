import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


SHELL = shutil.which("powershell") or shutil.which("pwsh")
EXPORTER = Path(__file__).resolve().parents[1] / "tools/export_project_server.ps1"
PROJECT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


@unittest.skipUnless(SHELL, "PowerShell is required for exporter tests")
class ProjectServerExportTest(unittest.TestCase):
    def run_script(self, text):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        script = folder / "test.ps1"
        script.write_text(text.replace("__EXPORTER__", str(EXPORTER).replace("'", "''")).replace(
            "__OUTPUT__", str(folder / "exports").replace("'", "''")), encoding="utf-8-sig")
        result = subprocess.run([SHELL, "-NoProfile", "-NonInteractive", "-File", str(script)],
                                capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout), folder / "exports"

    def scenario(self, scenario):
        return self.run_script(r'''
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference = 'Stop'
$root = [uri]'https://example.test/api/ProjectServer'
$uid = [guid]'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
$output = '__OUTPUT__'
. '__EXPORTER__' -BaseUrl $root -ProjectUid $uid -OutputDirectory $output
[IO.Directory]::CreateDirectory($output) | Out-Null
[IO.File]::WriteAllText((Join-Path $output 'previous.txt'), 'Previous valid export')
$global:Requests = [Collections.Generic.List[string]]::new()
$global:Scenario = '__SCENARIO__'
function Invoke-WebRequest { throw 'Real API calls are forbidden in this test.' }
function Get-ProjectServerJson([string]$Uri) {
    $global:Requests.Add($Uri)
    $parsed = [uri]$Uri
    if ($parsed.AbsolutePath.EndsWith('/Projects')) {
        if ($parsed.Query.Contains('catalog2')) {
            return [pscustomobject]@{ d = [pscustomobject]@{ results = @([pscustomobject]@{
                Id='bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'; Name='Another synthetic project'
            }) } }
        }
        $next = if ($global:Scenario -eq 'foreign_next') { 'https://other.invalid/api/Projects' } else {
            'https://example.test/api/ProjectServer/Projects?catalog2=1'
        }
        return [pscustomobject]@{value=@([pscustomobject]@{Id=$uid.ToString();Name=([string][char]0x0422)+'est project'});'@odata.nextLink'=$next}
    }
    if ($parsed.AbsolutePath.EndsWith('/Tasks')) {
        if ($global:Scenario -eq 'early_error') { throw 'Synthetic task API error' }
        if ($parsed.Query.Contains('tasks2')) {
            return [pscustomobject]@{value=@([pscustomobject]@{Id='33333333-3333-3333-3333-333333333333';Name='External';IsExternalTask=$true})}
        }
        return [pscustomobject]@{value=@(
            [pscustomobject]@{Id='11111111-1111-1111-1111-111111111111';Name='Parent'},
            [pscustomobject]@{Id='22222222-2222-2222-2222-222222222222';Name='Child'}
        );'odata.nextLink'='?tasks2=1'}
    }
    if ($parsed.AbsolutePath.EndsWith('/Tasklinks')) {
        if ($global:Scenario -eq 'empty_links') { return [pscustomobject]@{value=@()} }
        $numbers = if ($parsed.Query.Contains('links2')) { 6..11 } else { 0..5 }
        $links = @($numbers | ForEach-Object {
            [pscustomobject]@{Id=('00000000-0000-0000-0000-{0:d12}' -f ($_+100));DependencyType=1;LinkLag=0}
        })
        if ($parsed.Query.Contains('links2')) { return [pscustomobject]@{d=[pscustomobject]@{results=$links}} }
        return [pscustomobject]@{d=[pscustomobject]@{results=$links;__next='?links2=1'}}
    }
    if ($parsed.AbsolutePath.EndsWith('/Start')) {
        if ($global:Scenario -eq 'endpoint_error') { return [pscustomobject]@{Bad='missing ID'} }
        return [pscustomobject]@{d=[pscustomobject]@{Id='11111111-1111-1111-1111-111111111111'}}
    }
    if ($parsed.AbsolutePath.EndsWith('/End')) {
        return [pscustomobject]@{Id='22222222-2222-2222-2222-222222222222'}
    }
    throw 'Unexpected synthetic URL'
}
if ($global:Scenario -eq 'publish_error') {
    $global:Moves = 0
    function Move-Item {
        param([string]$LiteralPath,[string]$Destination)
        $global:Moves++
        if ($global:Moves -eq 2) { throw 'Synthetic publication error' }
        Microsoft.PowerShell.Management\Move-Item -LiteralPath $LiteralPath -Destination $Destination
    }
}
$failure = $null
try { $null = Export-ProjectServer $root $uid $output } catch { $failure = $_.Exception.Message }
$report = @{
    error=$failure; calls=$global:Requests.Count
    endpoint_calls=@($global:Requests | Where-Object { $_ -match '/(Start|End)\?' }).Count
    previous=[IO.File]::ReadAllText((Join-Path $output 'previous.txt'))
    locks=@(Get-ChildItem -LiteralPath ([IO.Path]::GetDirectoryName($output)) -Filter '*.export.lock').Count
}
ConvertTo-Json -InputObject $report -Compress
'''.replace("__SCENARIO__", scenario))

    def test_syntax(self):
        value, _ = self.run_script(r'''
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$tokens=$null; $errors=$null
$null=[Management.Automation.Language.Parser]::ParseFile('__EXPORTER__',[ref]$tokens,[ref]$errors)
if ($errors.Count -gt 0) { throw ($errors | Out-String) }
'{"syntax":"OK"}'
''')
        self.assertEqual(value["syntax"], "OK")

    def test_all_pages_and_more_than_eleven_links_resolve_both_endpoints_utf8(self):
        result, output = self.scenario("success")
        self.assertIsNone(result["error"], result)
        self.assertEqual(result["endpoint_calls"], 24)
        self.assertEqual(result["previous"], "Previous valid export")
        self.assertEqual(result["locks"], 0)
        manifest = json.loads((output / PROJECT / "export_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["task_count"], manifest["link_count"]), (3,12))
        self.assertTrue(manifest["tasks_complete"]); self.assertTrue(manifest["links_complete"])
        self.assertEqual(manifest["date_timezone"], "unspecified")
        tasks = json.loads((output / PROJECT / "tasks.json").read_text(encoding="utf-8"))
        links = json.loads((output / PROJECT / "task_links.json").read_text(encoding="utf-8"))
        self.assertTrue(all(t["ProjectUid"] == PROJECT for t in tasks))
        self.assertEqual(len(links),12)
        self.assertTrue(all(l["TaskStartId"] == tasks[0]["Id"] and l["TaskEndId"] == tasks[1]["Id"] for l in links))
        projects = json.loads((output / "projects.json").read_text(encoding="utf-8"))
        self.assertEqual(projects[0]["Name"], "\u0422est project")

    def test_empty_link_collection_is_preserved_as_array(self):
        result, output = self.scenario("empty_links")
        self.assertIsNone(result["error"],result)
        self.assertEqual(json.loads((output / PROJECT / "task_links.json").read_text(encoding="utf-8")), [])

    def test_failures_preserve_previous_export_and_do_not_claim_completeness(self):
        for scenario in ("early_error","endpoint_error","publish_error","foreign_next"):
            with self.subTest(scenario=scenario):
                result, output = self.scenario(scenario)
                self.assertIsNotNone(result["error"])
                self.assertEqual(result["previous"], "Previous valid export")
                self.assertFalse((output / PROJECT / "export_manifest.json").exists())
                self.assertEqual(result["locks"],0)
                self.assertEqual(sorted(p.name for p in output.iterdir()),["previous.txt"])
                if scenario == "foreign_next": self.assertEqual(result["calls"],1)
