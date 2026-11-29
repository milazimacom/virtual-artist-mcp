#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""virtual-artist-mcp: a read-only MCP server for a virtual artist or character.

One file, Python 3.8+, standard library only. Everything it says comes from one JSON file
(see character.example.json). It never generates anything; it hands out the description,
the rules, ready prompts and the published work, so any MCP client can make pictures,
clips and songs of the character consistently.

  python3 server.py character.json                      # stdio transport (Claude Desktop, Cursor, Cline...)
  python3 server.py character.json --http 8817          # streamable HTTP on 127.0.0.1:8817 (put nginx in front)
  python3 server.py character.json --call build_prompt '{"kind":"still","scene":"reads on a train"}'

Tools: get_character, get_rules, build_prompt, check_prompt, list_pictures, list_songs, list_films, get_film_shots.
"""
import os, re, sys, json, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = '1.0.1'
PROTOCOLS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
CAPABILITIES = {'tools': {'listChanged': False}, 'resources': {'listChanged': False, 'subscribe': False}, 'prompts': {'listChanged': False}}
LIMITS = {'scene': 1500, 'clothes': 400, 'hair': 40, 'kind': 40, 'text': 12000, 'film': 80}
BATCH_LIMIT = 20
_cache = {}


# ------------------------------------------------------------------ the character file
class Character:
    def __init__(self, path):
        self.path = os.path.abspath(path); self.dir = os.path.dirname(self.path); self.mtime = 0; self.data = {}
        self.load()

    def load(self):
        m = os.path.getmtime(self.path)
        if m != self.mtime:
            with open(self.path, encoding='utf-8') as f: self.data = json.load(f)
            self.mtime = m
        return self.data

    @property
    def K(self): return self.load()

    @property
    def name(self): return self.K['name']

    @property
    def site(self): return (self.K.get('site') or '').rstrip('/')

    def pron(self, key):
        """Pronouns from the file; she/her when it says nothing."""
        p = self.K.get('pronouns') or {}
        return p.get(key, {'subject': 'she', 'object': 'her', 'possessive': 'her', 'Subject': 'She', 'Possessive': 'Her'}[key])

    def url(self, u):
        """A site-relative address becomes absolute when the file names a site."""
        return self.site + u if (u or '').startswith('/') and self.site else u

    def read_json(self, ref):
        """A shots file: an absolute URL is not fetched; a relative path is read next to the character file."""
        if re.match(r'^https?://', ref or ''): raise ValueError('That film keeps its shots online: ' + ref)
        p = os.path.normpath(os.path.join(self.dir, ref.lstrip('/')))
        if not p.startswith(self.dir): raise ValueError('Shots file outside the character folder')
        if not os.path.exists(p): raise ValueError('The shots of that film are not in this folder. Online: ' + self.url(ref))
        m = os.path.getmtime(p)
        if _cache.get(p, (0, 0))[0] != m:
            with open(p, encoding='utf-8') as f: _cache[p] = (m, json.load(f))
        return _cache[p][1]


def text_arg(a, k, default=''):
    v = a.get(k, default)
    if v is None: v = default
    if not isinstance(v, str): raise ValueError('%s must be text' % k)
    if len(v) > LIMITS[k]: raise ValueError('%s is too long: at most %d characters' % (k, LIMITS[k]))
    return v


# ------------------------------------------------------------------ the work
def find_film(C, name):
    a = re.sub(r'[^a-z0-9]', '', (name or '').lower())
    for f in C.K.get('films', []):
        if a in (re.sub(r'[^a-z0-9]', '', f['title'].lower()), re.sub(r'[^a-z0-9]', '', f['id'])): return f
    raise ValueError('Unknown film. Use one of: ' + ', '.join(f['id'] for f in C.K.get('films', [])))


def check_words(C, t):
    """Words that pull a picture away from the character, and scenes the character is never put in."""
    P = C.K.get('prompting', {}); t2 = ' ' + re.sub(r'\s+', ' ', (t or '').lower()) + ' '; found = []
    for w in P.get('avoid_words', []):
        if re.search(r'\b%s\b' % re.escape(w), t2): found.append({'word': w, 'why': 'On the avoid list: it pulls the picture away from %s look.' % C.pron('possessive')})
    for pattern, why in P.get('never_patterns', []):
        m = re.search(pattern, t2)
        if m: found.append({'word': m.group(0).strip(), 'why': why})
    return found


def build_prompt(C, kind, scene, clothes='', hair=''):
    K = C.K; P = K['prompting']; T = P['templates']
    if kind not in T: raise ValueError('kind must be one of: ' + ', '.join(T))
    warnings = check_words(C, ' '.join((scene or '', clothes or '', hair or '')))
    styles = P.get('hair_styles') or {}
    hair_text = styles.get(hair or P.get('default_hair', 'down'), '' if not styles else None)
    if hair_text is None: raise ValueError('hair must be one of: ' + ', '.join(styles))
    look = K.get('look', {})
    fill = {'scene': (scene or '').strip().rstrip('.'), 'clothes': (clothes or '').strip() or P.get('default_clothes', ''), 'hair': hair_text,
            'name': K['name'], 'face': look.get('close_up', ''), 'figure': look.get('wide', ''), 'always': look.get('always', ''), 'ring': look.get('ring', '')}
    fill.update({k: v for k, v in look.items() if isinstance(v, str) and k not in fill})
    fill.update({k: C.pron(k) for k in ('subject', 'object', 'possessive', 'Subject', 'Possessive')})
    terms = K.get('terms', {})
    r = {'kind': kind, 'prompt': T[kind]['text'].format(**fill), 'how_to_use': T[kind].get('use', ''), 'reference_images': [C.url(u) for u in T[kind].get('references', [])],
         'label': terms.get('label', ''), 'terms': terms.get('summary', '')}
    if warnings: r['warnings'] = warnings
    return r


def tools(C):
    """The tool table, worded for this character."""
    K = C.K; n = K['name']; her = C.pron('possessive'); she = C.pron('subject'); obj = C.pron('object')
    T = K.get('prompting', {}).get('templates', {}); H = K.get('prompting', {}).get('hair_styles', {})
    films = ', '.join(f['id'] for f in K.get('films', [])) or 'the id or title of a film'
    terms = K.get('terms', {})

    def t_character(a): return {'name': n, 'what': K.get('statement', ''), 'look': K.get('look', {}), 'voice': K.get('voice', {}), 'wardrobe': K.get('wardrobe', {}),
                                'references': [dict(r, file=C.url(r.get('file', ''))) for r in K.get('references', [])], 'more': C.url(K.get('more', '/'))}
    def t_rules(a): return {'will_not': K.get('will_not', []), 'terms': terms, 'avoid_words': K.get('prompting', {}).get('avoid_words', []), 'licence': C.url(terms.get('licence', ''))}
    def t_prompt(a): return build_prompt(C, text_arg(a, 'kind', 'still'), text_arg(a, 'scene'), text_arg(a, 'clothes'), text_arg(a, 'hair'))
    def t_check(a):
        f = check_words(C, text_arg(a, 'text')); return {'ok': not f, 'found': f, 'will_not': K.get('will_not', [])}
    def t_pictures(a): return {'pictures': [dict(p, file=C.url(p.get('file', ''))) for p in K.get('pictures', [])], 'use': terms.get('summary', '')}
    def t_songs(a):
        r = {'songs': K.get('songs', [])}
        if 'song' in T: r['style_for_your_own_demo'] = T['song']['text']
        if K.get('write_a_song'): r['send_lyrics'] = C.url(K['write_a_song'])
        return r
    def t_films(a): return {'films': [{k: v for k, v in f.items() if k not in ('shots_file', 'still_pattern')} for f in K.get('films', [])]}
    def t_shots(a):
        f = find_film(C, text_arg(a, 'film')); shots = C.read_json(f['shots_file']); i = a.get('shot')
        if i is not None and (isinstance(i, bool) or not isinstance(i, int)): raise ValueError('shot must be a whole number')
        still = lambda k: C.url(f['still_pattern'] % (k + 1)) if f.get('still_pattern') else None
        head = lambda k, s: {'shot': k + 1, 'name': s.get('e'), 'starts_at_seconds': s.get('t'), 'still': still(k)}
        if i:
            if not 1 <= i <= len(shots): raise ValueError('shot must be between 1 and %d' % len(shots))
            return {'film': f['title'], 'page': C.url(f.get('page', '')), **head(i - 1, shots[i - 1]), 'details': {k: v for k, v in (shots[i - 1].get('r') or [])}}
        return {'film': f['title'], 'page': C.url(f.get('page', '')), 'shots': [head(k, s) for k, s in enumerate(shots)],
                'note': 'Call again with "shot" for how one shot was made.'}

    def schema(props=None, req=()): return {'type': 'object', 'properties': props or {}, 'required': list(req), 'additionalProperties': False}
    ANY = {'type': 'object', 'additionalProperties': True}
    OUT = {
        'get_character': {'type': 'object', 'required': ['name', 'what', 'look', 'voice', 'wardrobe', 'references', 'more'], 'properties': {'name': {'type': 'string'}, 'what': {'type': 'string'}, 'look': ANY, 'voice': ANY, 'wardrobe': ANY, 'references': {'type': 'array'}, 'more': {'type': 'string'}}, 'additionalProperties': False},
        'get_rules': {'type': 'object', 'required': ['will_not', 'terms', 'avoid_words', 'licence'], 'properties': {'will_not': {'type': 'array', 'items': {'type': 'string'}}, 'terms': ANY, 'avoid_words': {'type': 'array', 'items': {'type': 'string'}}, 'licence': {'type': 'string'}}, 'additionalProperties': False},
        'build_prompt': {'type': 'object', 'required': ['kind', 'prompt', 'how_to_use', 'reference_images', 'label', 'terms'], 'properties': {'kind': {'type': 'string'}, 'prompt': {'type': 'string'}, 'how_to_use': {'type': 'string'}, 'reference_images': {'type': 'array', 'items': {'type': 'string'}}, 'label': {'type': 'string'}, 'terms': {'type': 'string'}, 'warnings': {'type': 'array'}}, 'additionalProperties': False},
        'check_prompt': {'type': 'object', 'required': ['ok', 'found', 'will_not'], 'properties': {'ok': {'type': 'boolean'}, 'found': {'type': 'array'}, 'will_not': {'type': 'array', 'items': {'type': 'string'}}}, 'additionalProperties': False},
        'list_pictures': {'type': 'object', 'required': ['pictures', 'use'], 'properties': {'pictures': {'type': 'array'}, 'use': {'type': 'string'}}, 'additionalProperties': False},
        'list_songs': {'type': 'object', 'required': ['songs'], 'properties': {'songs': {'type': 'array'}, 'style_for_your_own_demo': {'type': 'string'}, 'send_lyrics': {'type': 'string'}}, 'additionalProperties': False},
        'list_films': {'type': 'object', 'required': ['films'], 'properties': {'films': {'type': 'array'}}, 'additionalProperties': False},
        'get_film_shots': {'type': 'object', 'required': ['film', 'page'], 'properties': {'film': {'type': 'string'}, 'page': {'type': 'string'}, 'shots': {'type': 'array'}, 'shot': {'type': 'integer'}, 'name': {'type': ['string', 'null']}, 'starts_at_seconds': {'type': ['number', 'null']}, 'still': {'type': ['string', 'null']}, 'details': ANY, 'note': {'type': 'string'}}, 'additionalProperties': False},
    }
    kinds = {k: v.get('name', k) for k, v in T.items()}
    return [
        ('get_character', 'Who %s is and how %s looks' % (n, she),
         'The fixed description of %s: face, figure, hair, colours, voice, wardrobe, and the reference pictures to give an image model. Read this before generating %s.' % (n, obj), schema(), OUT['get_character'], t_character),
        ('get_rules', 'The rules for using %s' % obj,
         'What %s will not do, the words to keep out of prompts, and the terms of use: who may make what, which label to add, when to ask first. Read it once per session; build_prompt and check_prompt apply the same rules for you.' % n, schema(), OUT['get_rules'], t_rules),
        ('build_prompt', 'Build a prompt for a picture, clip or song',
         'Use this when you want a picture, clip or song of %s. It returns a ready prompt with %s fixed description already filled in, the reference pictures to attach and how to use it. It checks your scene, clothes and hair against %s rules and lists anything it finds under warnings; the prompt is still returned, so fix the scene and call again. If you change the prompt afterwards, run check_prompt on the new text. It only writes text; it does not generate anything.' % (obj, her, her),
         schema({'kind': {'type': 'string', 'enum': list(T) or ['still'], 'description': '; '.join('%s = %s' % (k, v) for k, v in kinds.items())},
                 'scene': {'type': 'string', 'description': 'What %s is doing and where, in plain words. Example: "tunes a guitar on a hotel bed in the late afternoon".' % she},
                 'clothes': {'type': 'string', 'description': 'What %s wears. Leave empty for clothes that suit the place.' % she},
                 'hair': {'type': 'string', 'enum': list(H) or ['down'], 'description': 'Hair style. Colour, length and texture never change.'}}, ('kind', 'scene')), OUT['build_prompt'], t_prompt),
        ('check_prompt', 'Check a prompt against %s rules' % her,
         'Use this on any prompt you wrote yourself or edited after build_prompt, before you send it to an image or video model. It scans the text for words that pull the picture away from %s look and for scenes %s is never put in. Returns ok=true when the text is clean; otherwise found lists each word with the reason, and will_not repeats the rules it comes from. It reads text only and changes nothing.' % (her, she),
         schema({'text': {'type': 'string', 'description': 'The prompt to check, as you would send it to the model.'}}, ('text',)), OUT['check_prompt'], t_check),
        ('list_pictures', '%s pictures' % C.pron('Possessive'),
         'The published pictures of %s current look, each with a direct address, size and a one-line description of what it shows. Use it to pick a reference or to show someone what %s looks like; use build_prompt to make a new picture.' % (her, she), schema(), OUT['list_pictures'], t_pictures),
        ('list_songs', '%s songs' % C.pron('Possessive'),
         '%s released songs with where to hear each one, plus the style text for making a demo in %s sound with a music model. The recordings themselves are not included and are not for re-release.' % (C.pron('Possessive'), her), schema(), OUT['list_songs'], t_songs),
        ('list_films', '%s films' % C.pron('Possessive'),
         '%s music films: page, video address, length and number of shots. Use get_film_shots with a film id from this list to see how one was made.' % C.pron('Possessive'), schema(), OUT['list_films'], t_films),
        ('get_film_shots', 'How a film was made, shot by shot',
         'Every shot of one film in order, with its still. With "shot" it returns how that one shot was made: the model, what it was given, what it cost.',
         schema({'film': {'type': 'string', 'description': films}, 'shot': {'type': 'integer', 'minimum': 1, 'description': 'Shot number, for the details of one shot.'}}, ('film',)), OUT['get_film_shots'], t_shots),
    ]


# ------------------------------------------------------------------ JSON-RPC
class Server:
    def __init__(self, path):
        self.C = Character(path)

    def info(self):
        K = self.C.K; n = K['name']
        return {'name': re.sub(r'[^a-z0-9]+', '-', n.lower()).strip('-'), 'title': n, 'version': str(K.get('version', VERSION))}

    def instructions(self):
        K = self.C.K; t = K.get('terms', {})
        return K.get('instructions') or ('Read-only facts about %s: how %s looks, the rules for making pictures, clips and songs of %s, and %s published work. '
                                         'Call get_character and get_rules before you generate anything. %s' % (K['name'], self.C.pron('subject'), self.C.pron('object'), self.C.pron('possessive'), t.get('summary', '')))

    def rpc(self, m):
        rid = m.get('id'); method = m.get('method'); p = m.get('params')
        if not isinstance(p, dict): p = {}
        if isinstance(rid, bool) or not isinstance(rid, (str, int, float, type(None))): return err(None, -32600, 'Invalid request')
        if not isinstance(method, (str, type(None))): return err(rid, -32600, 'Invalid request')
        if 'method' not in m or rid is None: return None      # notification or a client's answer
        T = tools(self.C); table = {t[0]: t for t in T}
        try:
            if method == 'initialize':
                v = p.get('protocolVersion')
                # a known version is echoed; an unknown one (older or newer) gets the newest this server speaks
                r = {'protocolVersion': v if v in PROTOCOLS else PROTOCOLS[0], 'capabilities': CAPABILITIES, 'serverInfo': self.info(), 'instructions': self.instructions()}
            elif method == 'server/discover':
                # MCP 2026-07-28 discovery: the same facts as initialize in the newer shape; the server is stateless, so anyone may cache it
                r = {'resultType': 'complete', 'supportedVersions': list(PROTOCOLS), 'capabilities': CAPABILITIES, 'instructions': self.instructions(),
                     '_meta': {'io.modelcontextprotocol/serverInfo': self.info()}, 'ttlMs': 3600000, 'cacheScope': 'public'}
            elif method == 'ping': r = {}
            elif method == 'tools/list':
                r = {'tools': [{'name': a, 'title': b, 'description': c, 'inputSchema': d, 'outputSchema': o,
                                'annotations': {'title': b, 'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}} for a, b, c, d, o, _ in T]}
            elif method == 'tools/call':
                name = p.get('name')
                if not isinstance(name, str) or name not in table: return err(rid, -32602, 'Unknown tool')
                arg = p.get('arguments') or {}
                if not isinstance(arg, dict): return err(rid, -32602, 'arguments must be an object')
                try:
                    s = table[name][5](arg); r = {'content': [{'type': 'text', 'text': json.dumps(s, ensure_ascii=False, indent=1)}], 'structuredContent': s, 'isError': False}
                except ValueError as h: r = {'content': [{'type': 'text', 'text': str(h)[:300]}], 'isError': True}
                except (KeyError, TypeError, OSError): r = {'content': [{'type': 'text', 'text': 'That call could not be answered. Check the arguments.'}], 'isError': True}
            elif method == 'resources/list':
                r = {'resources': [{'uri': 'character://sheet', 'name': 'Character sheet', 'title': 'Character sheet', 'description': 'Everything fixed about %s, as JSON.' % self.C.name, 'mimeType': 'application/json'}]}
            elif method == 'resources/templates/list': r = {'resourceTemplates': []}
            elif method == 'resources/read':
                if p.get('uri') != 'character://sheet': return err(rid, -32002, 'Resource not found')
                r = {'contents': [{'uri': 'character://sheet', 'mimeType': 'application/json', 'text': json.dumps(self.C.K, ensure_ascii=False, indent=1)}]}
            elif method == 'prompts/list':
                r = {'prompts': [{'name': 'picture', 'title': 'A picture of %s' % self.C.name, 'description': 'A picture prompt with the fixed description filled in.', 'arguments': [{'name': 'scene', 'description': 'What %s is doing and where.' % self.C.pron('subject'), 'required': True}]}]}
            elif method == 'prompts/get':
                if p.get('name') != 'picture': return err(rid, -32602, 'Unknown prompt')
                arg = p.get('arguments') if isinstance(p.get('arguments'), dict) else {}
                s = build_prompt(self.C, 'still', text_arg(arg, 'scene', 'sings into a microphone in a small rehearsal room'))
                text = s['prompt'] + '\n\n' + s['how_to_use'] + ('\nAttach: ' + ', '.join(s['reference_images']) if s['reference_images'] else '') + '\n' + s['label']
                r = {'description': 'A picture of %s' % self.C.name, 'messages': [{'role': 'user', 'content': {'type': 'text', 'text': text}}]}
            else: return err(rid, -32601, 'Method not found')
            return {'jsonrpc': '2.0', 'id': rid, 'result': r}
        except ValueError as h: return err(rid, -32602, str(h)[:300])
        except Exception as h:
            print('rpc', method, repr(h)[:300], file=sys.stderr, flush=True)
            return err(rid, -32603, 'Internal error')

    def handle(self, m):
        """One message or a batch; None when there is nothing to answer."""
        if isinstance(m, list):
            if len(m) > BATCH_LIMIT: return err(None, -32600, 'At most %d messages in one batch' % BATCH_LIMIT)
            out = [x for x in (self.rpc(i) for i in m if isinstance(i, dict)) if x]
            return out or None
        if not isinstance(m, dict): return err(None, -32600, 'Invalid request')
        return self.rpc(m)


def err(rid, code, msg): return {'jsonrpc': '2.0', 'id': rid, 'error': {'code': code, 'message': msg}}


# ------------------------------------------------------------------ transports
def stdio(S):
    """MCP over stdio: one JSON-RPC message per line."""
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line: continue
        try: m = json.loads(line)
        except ValueError: m = None
        r = err(None, -32700, 'Parse error') if m is None else S.handle(m)
        if r is not None: out.write(json.dumps(r, ensure_ascii=False) + '\n'); out.flush()


def http(S, port, host='127.0.0.1'):
    class H(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'; server_version = 'virtual-artist-mcp'; sys_version = ''; timeout = 20
        def log_message(self, *a): pass
        def reply(self, code, body=None, extra=()):
            b = b'' if body is None else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            if b: self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(b))); self.send_header('Cache-Control', 'no-store')
            self.send_header('Access-Control-Allow-Origin', '*'); self.send_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'content-type, accept, authorization, mcp-protocol-version, mcp-session-id, last-event-id')
            for k, v in extra: self.send_header(k, v)
            self.end_headers()
            if b and self.command != 'HEAD': self.wfile.write(b)
        def do_OPTIONS(self): self.reply(204)
        def do_GET(self):
            if 'text/event-stream' in (self.headers.get('Accept') or ''): return self.reply(405, err(None, -32000, 'This server answers POST only; it has no event stream.'), (('Allow', 'POST, OPTIONS'),))
            self.reply(200, {'name': S.info()['name'], 'title': S.info()['title'], 'transport': 'streamable-http', 'how': 'POST JSON-RPC 2.0 messages here. Start with "initialize".', 'tools': [t[0] for t in tools(S.C)]})
        do_HEAD = do_GET
        def do_POST(self):
            try: n = int(self.headers.get('Content-Length') or 0)
            except ValueError: n = -1
            if n < 0 or n > 200000: self.close_connection = True; return self.reply(413, err(None, -32600, 'Too large'))
            try: m = json.loads(self.rfile.read(n).decode('utf-8')) if n else None
            except Exception: m = None
            if m is None: return self.reply(400, err(None, -32700, 'Parse error'))
            r = S.handle(m)
            return self.reply(200, r) if r is not None else self.reply(202)
    print('virtual-artist-mcp · %s · http://%s:%d/' % (S.C.name, host, port), file=sys.stderr, flush=True)
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == '__main__':
    args = sys.argv[1:]
    path = next((a for a in args if not a.startswith('--') and a.endswith('.json')), os.environ.get('CHARACTER_FILE', 'character.json'))
    S = Server(path)
    if '--call' in args:
        i = args.index('--call'); name = args[i + 1]; arg = json.loads(args[i + 2]) if len(args) > i + 2 else {}
        print(json.dumps(S.rpc({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': name, 'arguments': arg}}), ensure_ascii=False, indent=1))
    elif '--http' in args:
        i = args.index('--http'); port = int(args[i + 1]) if len(args) > i + 1 and args[i + 1].isdigit() else 8817
        http(S, port, os.environ.get('HOST', '127.0.0.1'))
    else:
        stdio(S)
