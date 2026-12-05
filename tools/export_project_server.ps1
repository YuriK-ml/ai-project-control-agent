param(
    [Parameter(Mandatory = $true)][uri]$BaseUrl,
    [Parameter(Mandatory = $true)][guid]$ProjectUid,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-JsonProperty($Value, [string]$Name) {
    if ($null -eq $Value) { return $null }
    $property = $Value.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return ,$property.Value
}

function Assert-ApiUri([uri]$Uri, [uri]$Root) {
    $prefix = $Root.AbsolutePath.TrimEnd('/') + '/'
    if ($Uri.Scheme -notin @('http', 'https') -or $Uri.Authority -ne $Root.Authority -or
        $Uri.Scheme -ne $Root.Scheme -or -not $Uri.AbsolutePath.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'API pagination must stay within the configured server API.'
    }
}

function Get-ProjectServerJson([string]$Uri) {
    $response = Invoke-WebRequest -Uri $Uri -Method Get -UseDefaultCredentials -UseBasicParsing `
        -Headers @{ Accept = 'application/json;odata=nometadata' } -TimeoutSec 120 -ErrorAction Stop
    return $response.Content | ConvertFrom-Json
}

function Get-ProjectServerCollection([uri]$Uri, [uri]$Root) {
    $seen = [Collections.Generic.HashSet[string]]::new()
    $all = [Collections.Generic.List[object]]::new()
    while ($null -ne $Uri) {
        Assert-ApiUri $Uri $Root
        if (-not $seen.Add($Uri.AbsoluteUri)) { throw 'Repeated API pagination URL.' }
        $page = Get-ProjectServerJson $Uri.AbsoluteUri
        $value = Get-JsonProperty $page 'value'
        $next = Get-JsonProperty $page '@odata.nextLink'
        if (-not $next) { $next = Get-JsonProperty $page 'odata.nextLink' }
        if ($null -eq $value) {
            $body = Get-JsonProperty $page 'd'
            $value = Get-JsonProperty $body 'results'
            $next = Get-JsonProperty $body '__next'
        }
        if ($null -eq $value) { throw 'Expected an OData collection.' }
        foreach ($row in $value) { $all.Add($row) }
        $Uri = if ($next) { [uri]::new($Uri, [string]$next) } else { $null }
    }
    return $all.ToArray()
}

function Get-ProjectServerEndpoint([uri]$Uri, [uri]$Root) {
    Assert-ApiUri $Uri $Root
    $value = Get-ProjectServerJson $Uri.AbsoluteUri
    $body = Get-JsonProperty $value 'd'
    if ($null -ne $body) { $value = $body }
    $id = Get-JsonProperty $value 'Id'
    if (-not $id) { throw 'Task link endpoint has no task identifier.' }
    return ([guid]$id).ToString()
}

function Write-ExportJson([string]$Path, $Value) {
    $json = ConvertTo-Json -InputObject $Value -Depth 100
    [IO.File]::WriteAllText($Path, $json, [Text.UTF8Encoding]::new($false))
}

function Export-ProjectServer([uri]$Root, [guid]$Uid, [string]$Directory) {
    if (-not $Root.IsAbsoluteUri -or $Root.Scheme -notin @('http', 'https') -or $Root.Query -or $Root.Fragment -or $Root.UserInfo) {
        throw 'BaseUrl must identify the ProjectServer REST API without credentials, query or fragment.'
    }
    $target = [IO.Path]::GetFullPath($Directory).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $parent = [IO.Path]::GetDirectoryName($target)
    if (-not $parent -or $target -eq [IO.Path]::GetPathRoot($target).TrimEnd('\')) {
        throw 'OutputDirectory must not be a filesystem root.'
    }
    [IO.Directory]::CreateDirectory($parent) | Out-Null
    if (Test-Path -LiteralPath $target) {
        if (-not (Test-Path -LiteralPath $target -PathType Container)) { throw 'OutputDirectory is not a directory.' }
        $entries = @((Get-Item -LiteralPath $target)) + @(Get-ChildItem -LiteralPath $target -Recurse -Force)
        if ($entries | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
            throw 'OutputDirectory must not contain filesystem links.'
        }
    }
    $suffix = [guid]::NewGuid().ToString()
    $stage = $target + '.staging-' + $suffix
    $backup = $target + '.previous-' + $suffix
    # All recursive cleanup targets are exact generated sibling paths, never API data.
    foreach ($path in @($stage, $backup)) {
        if ([IO.Path]::GetDirectoryName($path) -ne $parent) { throw 'Unsafe temporary export path.' }
    }
    $lock = $target + '.export.lock'
    $handle = [IO.File]::Open($lock, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        [IO.Directory]::CreateDirectory($stage) | Out-Null
        if (Test-Path -LiteralPath $target) {
            foreach ($entry in Get-ChildItem -LiteralPath $target -Force) {
                Copy-Item -LiteralPath $entry.FullName -Destination $stage -Recurse -Force
            }
        }
        $base = $Root.AbsoluteUri.TrimEnd('/')
        $uidText = $Uid.ToString()
        $projectApi = "$base/Projects(guid'$uidText')"
        $projects = @(Get-ProjectServerCollection ([uri]"$base/Projects?`$select=Id,Name") $Root |
            Select-Object Id, Name)
        $selected = @($projects | Where-Object { ([guid]$_.Id) -eq $Uid })
        if ($selected.Count -ne 1) { throw 'Selected project is missing or ambiguous in the catalog.' }
        $tasks = @(Get-ProjectServerCollection ([uri]"$projectApi/Tasks") $Root)
        if ($tasks.Count -eq 0) { throw 'No tasks returned.' }
        $taskIds = [Collections.Generic.HashSet[string]]::new()
        foreach ($task in $tasks) {
            if (-not $taskIds.Add(([guid]$task.Id).ToString())) { throw 'Duplicate task identifier.' }
            $existingUid = Get-JsonProperty $task 'ProjectUid'
            if ($existingUid -and ([guid]$existingUid) -ne $Uid) { throw 'Task belongs to another export.' }
            $task | Add-Member -NotePropertyName ProjectUid -NotePropertyValue $uidText -Force
        }
        $links = @(Get-ProjectServerCollection ([uri]"$projectApi/Tasklinks") $Root)
        $linkIds = [Collections.Generic.HashSet[string]]::new()
        foreach ($link in $links) {
            $linkUid = ([guid]$link.Id).ToString()
            if (-not $linkIds.Add($linkUid)) { throw 'Duplicate task link identifier.' }
            $existingUid = Get-JsonProperty $link 'ProjUid'
            if ($existingUid -and ([guid]$existingUid) -ne $Uid) { throw 'Link belongs to another export.' }
            $first = Get-ProjectServerEndpoint ([uri]"$projectApi/Tasklinks(guid'$linkUid')/Start?`$select=Id") $Root
            $second = Get-ProjectServerEndpoint ([uri]"$projectApi/Tasklinks(guid'$linkUid')/End?`$select=Id") $Root
            if (-not $taskIds.Contains($first) -or -not $taskIds.Contains($second)) {
                throw 'Endpoint task is missing from this export; do not infer cross-project ownership.'
            }
            $link | Add-Member -NotePropertyName ProjUid -NotePropertyValue $uidText -Force
            $link | Add-Member -NotePropertyName TaskStartId -NotePropertyValue $first -Force
            $link | Add-Member -NotePropertyName TaskEndId -NotePropertyValue $second -Force
        }
        $projectDirectory = Join-Path $stage $uidText
        [IO.Directory]::CreateDirectory($projectDirectory) | Out-Null
        $manifest = [ordered]@{
            source_system = 'project_server'; project_uid = $uidText; project_name = $selected[0].Name
            source_data_encoding = 'utf-8'; task_count = $tasks.Count; link_count = $links.Count
            tasks_complete = $true; links_complete = $true
            exported_at_utc = [DateTime]::UtcNow.ToString('o'); date_timezone = 'unspecified'
        }
        Write-ExportJson (Join-Path $stage 'projects.json') $projects
        Write-ExportJson (Join-Path $projectDirectory 'tasks.json') $tasks
        Write-ExportJson (Join-Path $projectDirectory 'task_links.json') $links
        Write-ExportJson (Join-Path $projectDirectory 'export_manifest.json') $manifest
        if (Test-Path -LiteralPath $target) { Move-Item -LiteralPath $target -Destination $backup }
        try {
            Move-Item -LiteralPath $stage -Destination $target
        } catch {
            if ((Test-Path -LiteralPath $backup) -and -not (Test-Path -LiteralPath $target)) {
                Move-Item -LiteralPath $backup -Destination $target
            }
            throw
        }
        if (Test-Path -LiteralPath $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }
        return $manifest
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
        $handle.Dispose()
        Remove-Item -LiteralPath $lock -Force
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    Export-ProjectServer $BaseUrl $ProjectUid $OutputDirectory
}
