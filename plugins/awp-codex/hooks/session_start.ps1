# Fetch an AWP MCP prompt once per Codex session using Windows PowerShell 5.1.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
[void][System.Reflection.Assembly]::LoadWithPartialName('System.Net.Http')
$ProtocolVersion = '2025-11-25'
$MaxResponseBytes = 1024 * 1024
$MaxContextBytes = 64 * 1024
$DeadlineSeconds = 7

function Get-TomlScalar([string] $Value) {
    $value = $Value.Trim()
    if ($value -match '^"((?:[^"\\]|\\.)*)"$') {
        return ($value | ConvertFrom-Json)
    }
    if ($value -match "^'([^']*)'$") {
        return $Matches[1]
    }
    if ($value -eq 'true') { return $true }
    if ($value -eq 'false') { return $false }
    return $value
}

function Read-AwpConfig {
    $configHome = $env:CODEX_HOME
    if ([string]::IsNullOrWhiteSpace($configHome)) {
        $configHome = Join-Path $env:USERPROFILE '.codex'
    }
    $configPath = Join-Path $configHome 'config.toml'
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
        throw 'awp_config_missing'
    }

    $sections = @{
        'mcp_servers.awp' = @{}
        'mcp_servers.awp.http_headers' = @{}
        'mcp_servers.awp.env_http_headers' = @{}
    }
    $section = ''
    foreach ($line in [System.IO.File]::ReadAllLines($configPath, [System.Text.Encoding]::UTF8)) {
        # A # inside a quoted URL, header or environment key is data.
        $trimmed = ($line -replace '^((?:[^"''#]|"(?:[^"\\]|\\.)*"|''[^'']*'')*)#.*$', '$1').Trim()
        if ($trimmed -match '^\[([^\]]+)\]$') {
            $section = $Matches[1]
            continue
        }
        if ($section -notin $sections.Keys -or $trimmed -eq '' -or $trimmed.StartsWith('#')) {
            continue
        }
        if ($trimmed -match '^([^=]+?)\s*=\s*(.*?)\s*$') {
            $key, $value = $Matches[1].Trim(), $Matches[2]
            if ($key.StartsWith('"') -or $key.StartsWith("'")) {
                $key = Get-TomlScalar $key
            }
            $sections[$section][$key] = Get-TomlScalar $value
        }
    }
    return $sections
}

function Get-AwpConnection {
    $sections = Read-AwpConfig
    $server = $sections['mcp_servers.awp']
    if ($server.ContainsKey('enabled') -and $server['enabled'] -eq $false) {
        throw 'awp_mcp_disabled'
    }
    $urlText = [string]($server['url'] | ForEach-Object { $_ })
    $uri = $null
    if (-not [System.Uri]::TryCreate($urlText, [System.UriKind]::Absolute, [ref]$uri)) {
        throw 'awp_loopback_mcp_url_required'
    }
    if ($uri.Scheme -notin @('http', 'https') -or
        $uri.Host -notin @('localhost', '127.0.0.1', '::1', '[::1]') -or
        $uri.UserInfo -ne '' -or $uri.Fragment -ne '' -or
        $uri.AbsolutePath.TrimEnd('/') -ne '/mcp') {
        throw 'awp_loopback_mcp_url_required'
    }

    $headers = @{}
    foreach ($entry in $sections['mcp_servers.awp.http_headers'].GetEnumerator()) {
        $headers[[string]$entry.Key] = [string]$entry.Value
    }
    foreach ($entry in $sections['mcp_servers.awp.env_http_headers'].GetEnumerator()) {
        $variable = [string]$entry.Value
        $headers[[string]$entry.Key] = [string](Get-Item -LiteralPath "Env:$variable").Value
    }
    if ($server.ContainsKey('bearer_token_env_var')) {
        $variable = [string]$server['bearer_token_env_var']
        $headers['Authorization'] = 'Bearer ' + [string](Get-Item -LiteralPath "Env:$variable").Value
    }
    $reserved = @('host', 'content-length', 'content-type', 'accept', 'mcp-protocol-version', 'mcp-session-id')
    foreach ($entry in $headers.GetEnumerator()) {
        if ([string]::IsNullOrWhiteSpace([string]$entry.Key) -or
            $reserved -contains ([string]$entry.Key).ToLowerInvariant() -or
            $null -eq $entry.Value) {
            throw 'awp_mcp_headers_invalid'
        }
    }
    return @{ Url = $uri.AbsoluteUri; Headers = $headers }
}

function Invoke-AwpRpc(
    [System.Net.Http.HttpClient] $Client,
    [string] $Url,
    [hashtable] $Headers,
    [string] $Method,
    [hashtable] $Params,
    [int] $Id,
    [System.Threading.CancellationToken] $CancellationToken
) {
    $payload = @{ jsonrpc = '2.0'; method = $Method; params = $Params }
    if ($Id -ge 0) { $payload.id = $Id }
    $request = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Url)
    $request.Content = New-Object System.Net.Http.StringContent(
        ($payload | ConvertTo-Json -Compress -Depth 10),
        [System.Text.Encoding]::UTF8,
        'application/json')
    $request.Headers.Accept.Clear()
    [void]$request.Headers.Accept.ParseAdd('application/json')
    [void]$request.Headers.Accept.ParseAdd('text/event-stream')
    foreach ($entry in $Headers.GetEnumerator()) {
        [void]$request.Headers.TryAddWithoutValidation([string]$entry.Key, [string]$entry.Value)
    }
    try {
        $response = $Client.SendAsync(
            $request,
            [System.Net.Http.HttpCompletionOption]::ResponseContentRead,
            $CancellationToken).GetAwaiter().GetResult()
        $raw = $response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
        if ($raw.Length -gt $MaxResponseBytes) { throw 'awp_mcp_response_too_large' }
        if ($Id -lt 0) {
            if ([int]$response.StatusCode -ne 202) { throw 'awp_mcp_notification_rejected' }
            return @{}
        }
        if ([int]$response.StatusCode -lt 200 -or [int]$response.StatusCode -ge 300 -or
            $response.Content.Headers.ContentType.MediaType -ne 'application/json' -or
            $response.Headers.Contains('Mcp-Session-Id')) {
            throw 'awp_stateless_json_mcp_required'
        }
        $body = [Text.Encoding]::UTF8.GetString($raw) | ConvertFrom-Json
        if ($body.jsonrpc -ne '2.0' -or [int]$body.id -ne $Id -or
            $null -ne $body.error -or $null -eq $body.result) {
            throw 'awp_mcp_request_failed'
        }
        return $body.result
    } finally {
        $request.Dispose()
        if ($null -ne $response) { $response.Dispose() }
    }
}

function Get-AwpPrompt([string] $SessionId) {
    $connection = Get-AwpConnection
    $handler = New-Object System.Net.Http.HttpClientHandler
    $handler.AllowAutoRedirect = $false
    $handler.UseProxy = $false
    $client = New-Object System.Net.Http.HttpClient($handler)
    $client.Timeout = [TimeSpan]::FromSeconds($DeadlineSeconds)
    $cancel = New-Object System.Threading.CancellationTokenSource
    $cancel.CancelAfter([TimeSpan]::FromSeconds($DeadlineSeconds))
    $headers = @{}
    foreach ($entry in $connection.Headers.GetEnumerator()) { $headers[$entry.Key] = $entry.Value }
    $headers['Content-Type'] = 'application/json'
    $headers['Accept'] = 'application/json, text/event-stream'
    try {
        $initialized = Invoke-AwpRpc $client $connection.Url $headers 'initialize' @{
            protocolVersion = $ProtocolVersion; capabilities = @{};
            clientInfo = @{ name = 'awp-codex-hook'; version = '0.3.0' }
        } 1 $cancel.Token
        $version = [string]$initialized.protocolVersion
        if ($version -notin @($ProtocolVersion, '2025-06-18', '2025-03-26')) {
            throw 'awp_mcp_protocol_unsupported'
        }
        if ($null -eq $initialized.capabilities.prompts) { throw 'awp_mcp_prompts_unavailable' }
        $headers['MCP-Protocol-Version'] = $version
        [void](Invoke-AwpRpc $client $connection.Url $headers 'notifications/initialized' @{} -1 $cancel.Token)
        $result = Invoke-AwpRpc $client $connection.Url $headers 'prompts/get' @{
            name = 'awp_agent_context'; arguments = @{ session_id = $SessionId }
        } 2 $cancel.Token
        if ($null -eq $result.messages -or @($result.messages).Count -eq 0) {
            throw 'awp_prompt_messages_required'
        }
        $texts = @()
        foreach ($message in @($result.messages)) {
            if ($message.role -ne 'user' -or $message.content.type -ne 'text' -or
                $message.content.text -isnot [string]) {
                throw 'awp_text_prompt_required'
            }
            $texts += [string]$message.content.text
        }
        $text = $texts -join "`n`n"
        if ([string]::IsNullOrWhiteSpace($text) -or
            [Text.Encoding]::UTF8.GetByteCount($text) -gt $MaxContextBytes) {
            throw 'awp_prompt_context_size_invalid'
        }
        return $text
    } finally {
        $cancel.Dispose()
        $client.Dispose()
        $handler.Dispose()
    }
}

function Invoke-AwpHook([hashtable] $Event) {
    if ($Event.hook_event_name -ne 'SessionStart' -or
        $Event.source -notin @('startup', 'resume', 'clear', 'fork')) { return }
    $sessionId = $Event.session_id
    if ($sessionId -isnot [string] -or [string]::IsNullOrWhiteSpace($sessionId) -or $sessionId.Length -gt 512) {
        throw 'awp_session_id_required'
    }
    $data = $env:PLUGIN_DATA
    if ([string]::IsNullOrWhiteSpace($data)) { $data = $env:CLAUDE_PLUGIN_DATA }
    if ([string]::IsNullOrWhiteSpace($data) -or -not [System.IO.Path]::IsPathRooted($data)) {
        throw 'awp_plugin_data_required'
    }
    $state = Join-Path $data 'prompt-sessions'
    [System.IO.Directory]::CreateDirectory($state) | Out-Null
    $sha = New-Object System.Security.Cryptography.SHA256Managed
    $key = ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($sessionId)))).Replace('-', '').ToLowerInvariant()
    $marker = Join-Path $state ($key + '.done')
    $lockPath = Join-Path $state ($key + '.lock')
    $lock = $null
    try {
        try {
            $lock = New-Object System.IO.FileStream($lockPath, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        } catch [System.IO.IOException] {
            return
        }
        if (Test-Path -LiteralPath $marker -PathType Leaf) {
            # The rules are already in context; asking again only tells the Daemon this session is open.
            if ($Event.source -eq 'resume') { try { [void](Get-AwpPrompt $sessionId) } catch { } }
            return
        }
        $text = Get-AwpPrompt $sessionId
        $output = @{ hookSpecificOutput = @{ hookEventName = 'SessionStart'; additionalContext = $text } } |
            ConvertTo-Json -Compress -Depth 10
        [Console]::Out.WriteLine($output)
        [System.IO.File]::WriteAllText($marker, '')
    } finally {
        if ($null -ne $lock) { $lock.Dispose() }
    }
}

try {
    [Console]::InputEncoding = New-Object Text.UTF8Encoding($false)
    [Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
    $raw = [Console]::In.ReadToEnd()
    if ([Text.Encoding]::UTF8.GetByteCount($raw) -gt 64 * 1024) { throw 'awp_hook_input_too_large' }
    $event = $raw | ConvertFrom-Json
    if ($event -isnot [pscustomobject]) { throw 'awp_hook_event_required' }
    $eventMap = @{}
    foreach ($property in $event.PSObject.Properties) { $eventMap[$property.Name] = $property.Value }
    Invoke-AwpHook $eventMap
    exit 0
} catch {
    [Console]::Error.WriteLine('AWP prompt Hook failed; no context injected. Check PowerShell, MCP configuration, TLS and Platform session.')
    exit 1
}
