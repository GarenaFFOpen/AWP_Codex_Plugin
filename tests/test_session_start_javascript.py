"""Portable tests of the exact JXA protocol helpers; Node is a test dependency only."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[1] / "plugins/awp-codex/hooks/session_start.js"
pytestmark = pytest.mark.skipif(not NODE, reason="Node is used only for portable JavaScript development tests")


def check(source):
    result = subprocess.run(
        [NODE, "-e", "const hook = require(process.argv[1]); const assert = require('node:assert/strict');\n" + source, str(SCRIPT)],
        capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8")


def test_configuration_headers_and_loopback_validation():
    check(r'''
const config = `[mcp_servers.awp]
url = "https://localhost:8865/mcp"
bearer_token_env_var = "TOKEN"
[mcp_servers.awp.http_headers]
X-Custom = 'value'
[mcp_servers.awp.env_http_headers]
X-User = "USER"
`;
const connection = hook.getConnection(config, key => ({TOKEN: 'secret', USER: 'user'})[key]);
assert.equal(connection.url, 'https://localhost:8865/mcp');
assert.deepEqual(connection.headers, {'X-Custom': 'value', 'X-User': 'user', Authorization: 'Bearer secret'});
assert.throws(() => hook.getConnection(config.replace('localhost', 'example.test'), () => ''), /loopback/);
assert.throws(() => hook.getConnection(config.replace('/mcp"', '/mcp#fragment"'), () => ''), /loopback/);
assert.throws(() => hook.getConnection(config.replace('url =', 'enabled = false\nurl ='), () => ''), /disabled/);
assert.throws(() => hook.getConnection(config, () => undefined), /headers_invalid|token_missing/);
assert.throws(() => hook.getConnection(config.replace('X-Custom', 'Host'), () => ''), /headers_invalid/);
assert.throws(() => hook.getConnection(config, () => 'a\r\nInjected: yes'), /headers_invalid/);
assert.equal(hook.getConnection('[mcp_servers.awp]\nurl = "http://[::1]:8865/mcp"', () => '').url, 'http://[::1]:8865/mcp');
''')


def test_protocol_sequence_and_prompt_validation():
    check(r'''
const calls = [];
const text = hook.fetchPrompt('session-1', (method, params, id, version) => {
    calls.push({method, params, id, version});
    if (method === 'initialize') return {protocolVersion:'2025-11-25', capabilities:{prompts:{}}};
    if (method === 'notifications/initialized') return {};
    return {messages:[{role:'user',content:{type:'text',text:'规则 中文'}},{role:'user',content:{type:'text',text:'more'}}]};
});
assert.equal(text, '规则 中文\n\nmore');
assert.deepEqual(calls.map(c => c.method), ['initialize','notifications/initialized','prompts/get']);
assert.deepEqual(calls[2].params, {name:'awp_agent_context',arguments:{session_id:'session-1'}});
assert.equal(calls[2].version,'2025-11-25');
for (const result of [{messages:[]},{messages:[{role:'user',content:{type:'image'}}]},
    {messages:[{role:'user',content:{type:'text',text:'中'.repeat(22000)}}]}]) {
    assert.throws(() => hook.fetchPrompt('session-1', method => method === 'initialize'
        ? {protocolVersion:'2025-11-25',capabilities:{prompts:{}}} : result));
}
assert.throws(() => hook.fetchPrompt('s', () => ({protocolVersion:'old'})), /unsupported/);
assert.throws(() => hook.fetchPrompt('s', () => ({protocolVersion:'2025-11-25',capabilities:{}})), /unavailable/);
''')


def test_toml_trailing_comments_and_quoted_hashes():
    check(r'''
const config = '[mcp_servers.awp] # local\nurl = "http://127.0.0.1:8865/mcp" # port\n';
const connection = hook.getConnection(config +
    '[mcp_servers.awp.http_headers] # headers\n"X-One" = "a#b" # header\nX-Two = \'a#b\' # header\n');
assert.equal(connection.url, 'http://127.0.0.1:8865/mcp');
assert.deepEqual(connection.headers, {'X-One':'a#b', 'X-Two':'a#b'});
assert.throws(() => hook.getConnection(config + 'enabled = false # disabled\n'), /disabled/);
''')


@pytest.mark.parametrize("case", ["redirect", "sse", "wrong_id", "rpc_error", "session_header", "oversized", "notification"])
def test_transport_rejections(case):
    check('const scenario = ' + json.dumps(case) + r''';
let status=200, contentType='application/json', headers='', id=2;
let body={jsonrpc:'2.0',id:2,result:{messages:[]}};
if(scenario==='redirect')status=302;
if(scenario==='sse')contentType='text/event-stream';
if(scenario==='wrong_id')body.id=3;
if(scenario==='rpc_error')body.error={code:0,message:'private'};
if(scenario==='session_header')headers='HTTP/1.1 200 OK\r\nMcp-Session-Id: abc\r\n';
if(scenario==='notification')id=-1;
const raw=scenario==='oversized'?'x'.repeat(1024*1024+1):JSON.stringify(body);
assert.throws(() => hook.validateRpc(status,contentType,headers,raw,id));
assert.deepEqual(hook.validateRpc(202,'','', '', -1),{});
assert.deepEqual(hook.validateRpc(200,'application/json; charset=utf-8','',JSON.stringify({jsonrpc:'2.0',id:2,result:{ok:true}}),2),{ok:true});
''')


def test_event_validation():
    check(r'''
const event={hook_event_name:'SessionStart',source:'startup',session_id:'session-1'};
assert.equal(hook.validateEvent(event),true);
assert.equal(hook.validateEvent({...event,source:'compact'}),false);
assert.equal(hook.validateEvent({...event,hook_event_name:'UserPromptSubmit'}),false);
for(const session_id of ['', ' ', 1, 'x'.repeat(513)])assert.throws(()=>hook.validateEvent({...event,session_id}));
for(const invalid of [null,[],1])assert.throws(()=>hook.validateEvent(invalid));
''')
