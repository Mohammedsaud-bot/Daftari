"""Record every spoken text of the ALC books website (books/bookN) with ElevenLabs.

Runs in GitHub Actions (.github/workflows/site-voices.yml).
Voice, model and speed come from tool/site_voice.json; the texts of each book
come from tool/site_texts/bookN.json ({clip key: text}, the key is the page's hsh()).

For each book, once all its clips are recorded, books/bookN/audio.mp3 and
audio.json are rebuilt from them, so the recorded voice is fixed in the site
and is the same for every student. A book is never half switched: until all
its clips exist, its old audio stays. Clips made so far wait in
tool/site_voice_cache, so if the monthly quota runs out the next run continues.
"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
CFG = json.load(open(os.path.join(ROOT, 'tool', 'site_voice.json')))
TEXTS = os.path.join(ROOT, 'tool', 'site_texts')
CACHE = os.path.join(ROOT, 'tool', 'site_voice_cache')
STATE_F = os.path.join(ROOT, 'tool', 'site_voice_state.json')
KEY = os.environ.get('ELEVENLABS_API_KEY', '').strip()
SIG = hashlib.sha1(json.dumps(CFG, sort_keys=True).encode()).hexdigest()[:12]


class QuotaOut(Exception):
    pass


def speakable(t):
    t = re.sub(r'_{2,}', '…', t)
    t = re.sub(r'\s*\(([^)]*)\)', r' \1', t)  # "take out (of)" -> "take out of"
    return t.strip()


def tts(text):
    body = {
        'text': speakable(text),
        'model_id': CFG['model_id'],
        'voice_settings': {
            'stability': CFG['stability'],
            'similarity_boost': CFG['similarity_boost'],
            'speed': CFG['speed'],
        },
    }
    req = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{CFG['voice_id']}?output_format=mp3_44100_128",
        data=json.dumps(body).encode(),
        headers={'xi-api-key': KEY, 'Content-Type': 'application/json', 'Accept': 'audio/mpeg'},
    )
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            msg = e.read().decode('utf-8', 'replace')
            if 'quota' in msg.lower() or e.code in (401, 402, 403):
                raise QuotaOut(f'HTTP {e.code}: {msg[:300]}')
            if e.code in (429, 500, 502, 503):
                time.sleep(5 * (attempt + 1))
                continue
            raise RuntimeError(f'HTTP {e.code}: {msg[:300]}')
        except urllib.error.URLError:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError('Too many retries')


def clean_mp3(raw, out):
    with tempfile.NamedTemporaryFile(suffix='.mp3', delete=False) as tmp:
        tmp.write(raw)
    # mono, steady loudness, a short lead-in so the first word is never clipped
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-i', tmp.name,
                    '-af', 'adelay=120:all=1,loudnorm=I=-16:TP=-1.5:LRA=11',
                    '-ac', '1', '-ar', '44100', '-b:a', '80k', '-map_metadata', '-1',
                    '-id3v2_version', '0', out], check=True)
    os.unlink(tmp.name)


def main():
    if not KEY:
        print('::error title=Missing key::Add the ElevenLabs API key as a repository secret named ELEVENLABS_API_KEY')
        sys.exit(1)
    state = json.load(open(STATE_F)) if os.path.exists(STATE_F) else {}
    books = sorted(os.listdir(TEXTS), key=lambda f: int(re.sub(r'\D', '', f)))
    os.makedirs(CACHE, exist_ok=True)
    done_books, made = [], 0
    try:
        for f in books:
            book = f[:-5]
            if state.get(book) == SIG:
                continue
            texts = json.load(open(os.path.join(TEXTS, f), encoding='utf-8'))
            bdir = os.path.join(CACHE, book)
            os.makedirs(bdir, exist_ok=True)
            todo = [k for k in texts if not os.path.exists(os.path.join(bdir, f'{SIG}-{k}.mp3'))]
            print(f'{book}: {len(todo)} of {len(texts)} clips to record '
                  f'({sum(len(texts[k]) for k in todo)} characters)')
            for i, k in enumerate(todo, 1):
                clean_mp3(tts(texts[k]), os.path.join(bdir, f'{SIG}-{k}.mp3'))
                made += 1
                if i % 25 == 0:
                    print(f'  {i}/{len(todo)}')
            # all clips ready: rebuild the book's audio pack
            pack, buf = {}, bytearray()
            for k in texts:
                b = open(os.path.join(bdir, f'{SIG}-{k}.mp3'), 'rb').read()
                pack[k] = [len(buf), len(b)]
                buf += b
            dest = os.path.join(ROOT, 'books', book)
            open(os.path.join(dest, 'audio.mp3'), 'wb').write(buf)
            json.dump(pack, open(os.path.join(dest, 'audio.json'), 'w'), separators=(',', ':'))
            state[book] = SIG
            shutil.rmtree(bdir)
            done_books.append(book)
            print(f'{book}: new audio ready ({len(buf) // 1024} KB)')
    except QuotaOut as e:
        print(f'::warning title=ElevenLabs stopped::{e}. Clips made so far are kept; run again after the quota renews.')
    finally:
        json.dump(state, open(STATE_F, 'w'), indent=1)
        left = [f[:-5] for f in books if state.get(f[:-5]) != SIG]
        print(f'Recorded {made} clips. Books finished this run: {done_books or "none"}. Books left: {left or "none"}')
        with open(os.environ.get('GITHUB_STEP_SUMMARY', os.devnull), 'a') as s:
            s.write(f'Recorded {made} clips\n\nFinished: {done_books or "none"}\n\nLeft: {left or "none"}\n')
    if done_books:
        # new service-worker cache name so returning students get the new audio
        sw = os.path.join(ROOT, 'sw.js')
        src = open(sw).read()
        src = re.sub(r'const C="[^"]*"', f'const C="alc-lib3-{SIG}-{len(state)}-{int(time.time())}"', src, 1)
        open(sw, 'w').write(src)


if __name__ == '__main__':
    main()
