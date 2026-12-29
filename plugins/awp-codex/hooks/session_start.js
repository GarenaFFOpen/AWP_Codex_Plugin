/* macOS JXA Hook. Pure protocol helpers are also exercised by development tests. */
'use strict';

var PROTOCOL_VERSION = '2025-11-25';
var MAX_RESPONSE_BYTES = 1024 * 1024;
var MAX_CONTEXT_BYTES = 64 * 1024;

function utf8Size(text) {
    return unescape(encodeURIComponent(text)).length;
}

function parseConfig(text) {
    var sections = {
        'mcp_servers.awp': {},
        'mcp_servers.awp.http_headers': {},
        'mcp_servers.awp.env_http_headers': {}
    };
    var section = '';
    text.split(/\r?\n/).forEach(function (line) {
        // A # inside a quoted URL, header or environment key is data.
        line = line.replace(/^((?:[^"'#]|"(?:[^"\\]|\\.)*"|'[^']*')*)#.*$/, '$1').trim();
        var heading = /^\[([^\]]+)\]$/.exec(line);
        if (heading) { section = heading[1]; return; }
        if (!Object.prototype.hasOwnProperty.call(sections, section) || !line || line[0] === '#') { return; }
        var pair = /^([^=]+?)\s*=\s*(.*?)\s*$/.exec(line);
        if (!pair) { return; }
        var key = pair[1].trim();
        if (key[0] === '"') { key = JSON.parse(key); }
        var value = pair[2];
        if (/^"(?:[^"\\]|\\.)*"$/.test(value)) { value = JSON.parse(value); }
        else if (/^'[^']*'$/.test(value)) { value = value.slice(1, -1); }
        else if (value === 'true') { value = true; }
        else if (value === 'false') { value = false; }
        Object.defineProperty(sections[section], key, { value: value, enumerable: true, configurable: true });
    });
    return sections;
}

function getConnection(text, environment) {
    var sections = parseConfig(text);
    var server = sections['mcp_servers.awp'];
    if (server.enabled === false) { throw new Error('awp_mcp_disabled'); }
    var url = server.url;
    if (typeof url !== 'string' || !/^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?\/mcp\/?(\?[^#\s]*)?$/i.test(url)) {
        throw new Error('awp_loopback_mcp_url_required');
    }
    var headers = {};
    function addHeader(key, value) {
        if (!/^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/.test(key) ||
            /^(host|content-length|content-type|accept|mcp-protocol-version|mcp-session-id)$/i.test(key) ||
            typeof value !== 'string' || /[\r\n\u0000]/.test(value)) {
            throw new Error('awp_mcp_headers_invalid');
        }
        Object.defineProperty(headers, key, { value: value, enumerable: true, configurable: true });
    }
    Object.keys(sections['mcp_servers.awp.http_headers']).forEach(function (key) {
        addHeader(key, sections['mcp_servers.awp.http_headers'][key]);
    });
    Object.keys(sections['mcp_servers.awp.env_http_headers']).forEach(function (key) {
        addHeader(key, environment(sections['mcp_servers.awp.env_http_headers'][key]));
    });
    if (server.bearer_token_env_var !== undefined) {
        var token = environment(server.bearer_token_env_var);
        if (typeof token !== 'string') { throw new Error('awp_mcp_token_missing'); }
        addHeader('Authorization', 'Bearer ' + token);
    }
    return { url: url, headers: headers };
}

function validateEvent(event) {
    if (!event || typeof event !== 'object' || Array.isArray(event)) { throw new Error('awp_hook_event_required'); }
    if (event.hook_event_name !== 'SessionStart' || ['startup', 'resume', 'clear', 'fork'].indexOf(event.source) < 0) { return false; }
    if (typeof event.session_id !== 'string' || !event.session_id.trim() || event.session_id.length > 512) {
        throw new Error('awp_session_id_required');
    }
    return true;
}

function validateRpc(status, contentType, headers, raw, id) {
    if (utf8Size(raw) > MAX_RESPONSE_BYTES) { throw new Error('awp_mcp_response_too_large'); }
    if (id < 0) {
        if (status !== 202) { throw new Error('awp_mcp_notification_rejected'); }
        return {};
    }
    if (status < 200 || status >= 300 || contentType.split(';')[0].trim().toLowerCase() !== 'application/json' ||
        /^mcp-session-id\s*:/im.test(headers)) { throw new Error('awp_stateless_json_mcp_required'); }
    var body = JSON.parse(raw);
    if (!body || body.jsonrpc !== '2.0' || body.id !== id || body.error != null || body.result == null) {
        throw new Error('awp_mcp_request_failed');
    }
    return body.result;
}

function fetchPrompt(sessionId, rpc) {
    var initialized = rpc('initialize', {
        protocolVersion: PROTOCOL_VERSION, capabilities: {},
        clientInfo: { name: 'awp-codex-hook', version: '0.3.0' }
    }, 1);
    var version = initialized.protocolVersion;
    if ([PROTOCOL_VERSION, '2025-06-18', '2025-03-26'].indexOf(version) < 0) { throw new Error('awp_mcp_protocol_unsupported'); }
    if (!initialized.capabilities || initialized.capabilities.prompts == null) { throw new Error('awp_mcp_prompts_unavailable'); }
    rpc('notifications/initialized', {}, -1, version);
    var result = rpc('prompts/get', {
        name: 'awp_agent_context', arguments: { session_id: sessionId }
    }, 2, version);
    if (!Array.isArray(result.messages) || !result.messages.length) { throw new Error('awp_prompt_messages_required'); }
    var text = result.messages.map(function (message) {
        if (!message || message.role !== 'user' || !message.content || message.content.type !== 'text' ||
            typeof message.content.text !== 'string') { throw new Error('awp_text_prompt_required'); }
        return message.content.text;
    }).join('\n\n');
    if (!text.trim() || utf8Size(text) > MAX_CONTEXT_BYTES) { throw new Error('awp_prompt_context_size_invalid'); }
    return text;
}

// osascript calls run(). Foundation and libc are provided by macOS itself.
function run() {
    ObjC.import('Foundation');
    ObjC.bindFunction('open', ['int', ['char *', 'int', 'int']]);
    ObjC.bindFunction('flock', ['int', ['int', 'int']]);
    ObjC.bindFunction('close', ['int', ['int']]);
    ObjC.bindFunction('CC_SHA256', ['void *', ['void *', 'unsigned int', 'void *']]);
    var fm = $.NSFileManager.defaultManager;
    var fd = -1;
    var scratch = '';
    var known = false;
    function environment(key) {
        var value = $.NSProcessInfo.processInfo.environment.objectForKey($(String(key)));
        return value.isNil() ? undefined : ObjC.unwrap(value);
    }
    function read(path) {
        var value = $.NSString.stringWithContentsOfFileEncodingError($(path), $.NSUTF8StringEncoding, Ref());
        if (value.isNil()) { throw new Error('awp_file_read_failed'); }
        return ObjC.unwrap(value);
    }
    function write(path, value) {
        if (!$(value).writeToFileAtomicallyEncodingError($(path), true, $.NSUTF8StringEncoding, Ref())) {
            throw new Error('awp_file_write_failed');
        }
    }
    function mkdir(path) {
        var attrs = $.NSDictionary.dictionaryWithObjectForKey($.NSNumber.numberWithInt(448), $.NSFilePosixPermissions);
        if (!fm.createDirectoryAtPathWithIntermediateDirectoriesAttributesError($(path), true, attrs, Ref())) {
            throw new Error('awp_directory_failed');
        }
    }
    try {
        var input = $.NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile;
        if (input.length > 65536) { throw new Error('awp_hook_input_too_large'); }
        var event = JSON.parse(ObjC.unwrap($.NSString.alloc.initWithDataEncoding(input, $.NSUTF8StringEncoding)));
        if (!validateEvent(event)) { return; }
        var data = environment('PLUGIN_DATA') || environment('CLAUDE_PLUGIN_DATA');
        if (!data || data[0] !== '/') { throw new Error('awp_plugin_data_required'); }
        var state = data + '/prompt-sessions';
        mkdir(state);
        var source = $(event.session_id).dataUsingEncoding($.NSUTF8StringEncoding);
        var digest = $.NSMutableData.dataWithLength(32);
        $.CC_SHA256(source.bytes, source.length, digest.mutableBytes);
        var alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
        var encoded = ObjC.unwrap(digest.base64EncodedStringWithOptions(0));
        var key = '', buffer = 0, bits = 0;
        for (var i = 0; i < encoded.length && encoded[i] !== '='; i++) {
            buffer = (buffer << 6) | alphabet.indexOf(encoded[i]);
            bits += 6;
            if (bits >= 8) {
                bits -= 8;
                key += ('0' + ((buffer >>> bits) & 255).toString(16)).slice(-2);
            }
        }
        if (!/^[0-9a-f]{64}$/.test(key)) { throw new Error('awp_session_hash_failed'); }
        // Darwin O_CREAT | O_RDWR, mode 0600; flock releases even on forced exit.
        fd = $.open(state + '/' + key + '.lock', 0x202, 384);
        if (fd < 0) { throw new Error('awp_lock_failed'); }
        if ($.flock(fd, 6) !== 0) { return; } // LOCK_EX | LOCK_NB
        var marker = state + '/' + key + '.done';
        // The rules are already in context; asking again only tells the Daemon this session is open.
        known = fm.fileExistsAtPath($(marker));
        if (known && event.source !== 'resume') { return; }
        var home = environment('CODEX_HOME') || (environment('HOME') + '/.codex');
        var connection = getConnection(read(home + '/config.toml'), environment);
        scratch = ObjC.unwrap($.NSTemporaryDirectory()) + 'awp-hook-' + ObjC.unwrap($.NSUUID.UUID.UUIDString);
        mkdir(scratch);
        var started = Date.now();
        var headerLines = ['Content-Type: application/json', 'Accept: application/json, text/event-stream'];
        Object.keys(connection.headers).forEach(function (key) { headerLines.push(key + ': ' + connection.headers[key]); });
        var text = fetchPrompt(event.session_id, function (method, params, id, version) {
            var remaining = 7 - (Date.now() - started) / 1000;
            if (remaining <= 0) { throw new Error('awp_mcp_timeout'); }
            var payload = { jsonrpc: '2.0', method: method, params: params };
            if (id >= 0) { payload.id = id; }
            write(scratch + '/request', JSON.stringify(payload));
            write(scratch + '/headers', headerLines.concat(version ? ['MCP-Protocol-Version: ' + version] : []).join('\n') + '\n');
            var task = $.NSTask.alloc.init;
            task.launchPath = '/usr/bin/curl';
            task.arguments = $([
                '-q', '--silent', '--show-error', '--globoff', '--proxy', '', '--noproxy', '*',
                '--proto', '=http,https', '--max-time', String(remaining), '--max-filesize', String(MAX_RESPONSE_BYTES),
                '--request', 'POST', '--header', '@' + scratch + '/headers', '--data-binary', '@' + scratch + '/request',
                '--dump-header', scratch + '/response-headers', '--output', scratch + '/response',
                '--write-out', '%{http_code}\n%{content_type}', '--url', connection.url
            ]);
            var output = $.NSPipe.pipe;
            task.standardOutput = output;
            task.standardError = $.NSFileHandle.fileHandleWithNullDevice;
            task.launch;
            var metadata = output.fileHandleForReading.readDataToEndOfFile;
            task.waitUntilExit;
            if (task.terminationStatus !== 0) { throw new Error('awp_mcp_transport_failed'); }
            var parts = ObjC.unwrap($.NSString.alloc.initWithDataEncoding(metadata, $.NSUTF8StringEncoding)).split('\n');
            return validateRpc(Number(parts[0]), parts[1] || '', read(scratch + '/response-headers'), read(scratch + '/response'), id);
        });
        if (known) { return; }
        var result = JSON.stringify({ hookSpecificOutput: { hookEventName: 'SessionStart', additionalContext: text } }) + '\n';
        $.NSFileHandle.fileHandleWithStandardOutput.writeData($(result).dataUsingEncoding($.NSUTF8StringEncoding));
        write(marker, '');
    } catch (error) {
        if (known) { return; }
        // Never expose tokens, response bodies, configuration or event contents.
        throw new Error('AWP prompt Hook failed; no context injected. Check macOS, MCP configuration, TLS and Platform session.');
    } finally {
        if (scratch) { fm.removeItemAtPathError($(scratch), Ref()); }
        if (fd >= 0) { $.close(fd); }
    }
}

if (typeof module !== 'undefined') {
    module.exports = { parseConfig: parseConfig, getConnection: getConnection, validateEvent: validateEvent,
        validateRpc: validateRpc, fetchPrompt: fetchPrompt, utf8Size: utf8Size };
}
