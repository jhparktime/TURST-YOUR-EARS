"""Audio-only transcription through the Mindlogic gateway STT (Soniox stt-async-v5 / v6).

Async API: upload each WAV, then poll the operation. Billing is per audio minute at upload;
results append to <work>/<model>/<split>.jsonl (resumable) and the CSV is rebuilt each run.

    python -m scripts.api_stt --public /data/tye-ko-asr-v2 --split eval \
        --references /data/tye-ko-asr-v2/eval/references.json --models stt-async-v5 --limit 3
"""
import argparse
import csv
import json
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.api_correct import api_key
from scripts.baseline import load_inputs
from server import scoring_v2

URL = 'https://factchat-cloud.mindlogic.ai/v1/gateway/audio/transcriptions/'


def call(request):
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode('utf-8', 'replace')
            if exc.code not in (429, 503) or attempt == 4:  # 502 = engine error, charged jobs are not retried blindly
                return {'status': 'failed', 'error': f'HTTP {exc.code}: {detail}'}
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 4:
                return {'status': 'failed', 'error': repr(exc)}
        time.sleep(2 ** attempt * 3)


def transcribe(key, model, wav):
    boundary = uuid.uuid4().hex
    fields = [('model', model), ('language_hints', 'ko'), ('enable_speaker_diarization', 'false')]
    body = b''.join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields)
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{wav.name}"\r\n'
             f'Content-Type: audio/wav\r\n\r\n').encode() + wav.read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
    started = call(urllib.request.Request(URL, body, method='POST', headers={
        'Authorization': f'Bearer {key}', 'Content-Type': f'multipart/form-data; boundary={boundary}'}))
    if 'operation_id' not in started:
        return {'error': started.get('error', str(started))}
    poll = urllib.request.Request(f"{URL}{started['operation_id']}/", headers={'Authorization': f'Bearer {key}'})
    while True:
        time.sleep(3)
        result = call(poll)
        if result.get('status') == 'completed':
            return {'prediction': ' '.join((result.get('text') or '').split()),
                    'duration_seconds': started.get('duration_seconds'), 'credits': started.get('credits_charged')}
        if result.get('status') == 'failed':
            return {'error': result.get('error'), 'credits': started.get('credits_charged')}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--public', type=Path, required=True, help='Extracted participant ZIP root.')
    parser.add_argument('--split', default='eval')
    parser.add_argument('--references', type=Path)
    parser.add_argument('--models', nargs='+', default=['stt-async-v5'])
    parser.add_argument('--work', type=Path, default=Path('runs/api'))
    parser.add_argument('--limit', type=int)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--key-var', default='MINDLOGIC_API_KEY', help='Environment/.env variable holding the key.')
    args = parser.parse_args()
    rows = load_inputs(args.public / args.split / 'inputs.json')[:args.limit]
    refs = scoring_v2.validate_manifest(json.loads(args.references.read_text(encoding='utf-8'))) if args.references else None
    key = api_key(args.key_var)
    for model in args.models:
        log = args.work / model / f'{args.split}.jsonl'
        log.parent.mkdir(parents=True, exist_ok=True)
        done = {}
        if log.exists():
            for line in log.read_text(encoding='utf-8').splitlines():
                record = json.loads(line)
                if 'prediction' in record:
                    done[record['id']] = record
        lock = threading.Lock()

        def work(row):
            record = {'id': row['id'], 'model': model, **transcribe(key, model, args.public / args.split / row['audio'])}
            with lock, log.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + '\n')
            return record

        with ThreadPoolExecutor(args.workers) as pool:
            for record in pool.map(work, [r for r in rows if r['id'] not in done]):
                if 'prediction' in record:
                    done[record['id']] = record
                else:
                    print(f'  {model} {record["id"]}: {record["error"]}')
        predictions = {r['id']: done[r['id']]['prediction'] for r in rows if r['id'] in done}
        with (log.parent / f'{args.split}.csv').open('w', encoding='utf-8', newline='') as handle:
            csv.writer(handle).writerows([['id', 'prediction'], *predictions.items()])
        credits = sum(float(r.get('credits') or 0) for r in map(json.loads, log.read_text(encoding='utf-8').splitlines()))
        line = f'{model} | {len(predictions)}/{len(rows)} | credits logged {credits:g}'
        if refs and predictions:
            m = scoring_v2.score(predictions, [r for r in refs if r['id'] in predictions])
            line += f" | Micro CER {m['micro_cer']:.3f} (draft {m['draft_micro_cer']:.3f})"
        print(line, flush=True)


if __name__ == '__main__':
    main()
