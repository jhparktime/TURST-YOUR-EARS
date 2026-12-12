"""Text-only draft correction through the Mindlogic API gateway (OpenAI-compatible chat).

Any `llm` model the gateway lists works (gpt-6.1-terra, gpt-6.2-sol, gpt-6-luna, claude-*, gemini-*, ...).
The gateway chat endpoint is text-only, so this is the text-only condition with the fixed v2 prompt.
Results append to <work>/<model>/<split>.jsonl (resumable); the CSV is rebuilt from it each run.

    python -m scripts.api_correct --inputs datasets/tye-ko-asr-v2/eval/inputs.json \
        --references datasets/tye-ko-asr-v2/eval/references.json --models gpt-6.1-terra --limit 20
"""
import argparse
import csv
import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.baseline import PROMPTS, SYSTEM, load_inputs
from server import scoring_v2

URL = 'https://factchat-cloud.mindlogic.ai/v1/gateway/chat/completions/'


def api_key(name='MINDLOGIC_API_KEY'):
    key = os.environ.get(name, '')
    env = Path('.env')
    if not key and env.exists():
        for line in env.read_text(encoding='utf-8').splitlines():
            if line.startswith(name + '='):
                key = line.split('=', 1)[1].strip().strip('"\'')
    if not key:
        raise SystemExit(f'{name} is missing (environment or .env).')
    return key


def correct(key, model, draft, effort, max_tokens):
    body = {'model': model, 'max_tokens': max_tokens,
            'messages': [{'role': 'system', 'content': SYSTEM},
                         {'role': 'user', 'content': PROMPTS['text-only'] + draft}]}
    if effort:
        body['reasoning_effort'] = effort
    request = urllib.request.Request(URL, json.dumps(body).encode(), method='POST', headers={
        'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'})
    for attempt in range(5):
        started = time.time()
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                data = json.load(response)
            choice = data['choices'][0]
            return {'prediction': ' '.join((choice['message'].get('content') or '').split()),
                    'finish_reason': choice.get('finish_reason'), 'usage': data.get('usage'),
                    'credits': response.headers.get('X-Credits-Charged'),
                    'seconds': round(time.time() - started, 2)}
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode('utf-8', 'replace')
            if exc.code not in (429, 500, 502, 503) or attempt == 4:
                return {'error': f'HTTP {exc.code}: {detail}'}
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 4:
                return {'error': repr(exc)}
        time.sleep(2 ** attempt * 3)


def run(model, rows, args, key):
    log = args.work / model.replace('/', '_') / f'{args.split}.jsonl'
    log.parent.mkdir(parents=True, exist_ok=True)
    done = {}
    if log.exists():
        for line in log.read_text(encoding='utf-8').splitlines():
            record = json.loads(line)
            if 'prediction' in record:  # API errors are retried on the next run
                done[record['id']] = record
    todo = [row for row in rows if row['id'] not in done]
    lock = threading.Lock()

    def work(row):
        record = {'id': row['id'], 'model': model, **correct(key, model, row['draft'], args.reasoning_effort, args.max_tokens)}
        with lock, log.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + '\n')
        return record

    with ThreadPoolExecutor(args.workers) as pool:
        for record in pool.map(work, todo):
            if 'prediction' in record:
                done[record['id']] = record
            else:
                print(f'  {model} {record["id"]}: {record["error"]}')
    predictions = {row['id']: done[row['id']]['prediction'] for row in rows if row['id'] in done}
    with (log.parent / f'{args.split}.csv').open('w', encoding='utf-8', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(['id', 'prediction'])
        writer.writerows(predictions.items())
    tokens = sum((done[i].get('usage') or {}).get('total_tokens', 0) for i in predictions)
    capped = sum(done[i].get('finish_reason') == 'length' for i in predictions)
    return predictions, tokens, capped


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--references', type=Path, help='Score the finished rows (Train/Eval only).')
    parser.add_argument('--models', nargs='+', required=True)
    parser.add_argument('--split', default='eval')
    parser.add_argument('--work', type=Path, default=Path('runs/api'))
    parser.add_argument('--limit', type=int, help='First N rows only (smoke test).')
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--max-tokens', type=int, default=16000, help='Reasoning models need >= ~4096.')
    parser.add_argument('--reasoning-effort', choices=['low', 'medium', 'high'])
    parser.add_argument('--key-var', default='MINDLOGIC_API_KEY', help='Environment/.env variable holding the key.')
    args = parser.parse_args()
    rows = load_inputs(args.inputs)[:args.limit]
    refs = scoring_v2.validate_manifest(json.loads(args.references.read_text(encoding='utf-8'))) if args.references else None
    key = api_key(args.key_var)
    print('model | rows | Micro CER | draft CER | slot restore | harm | clean changed | tokens | length-capped')
    for model in args.models:
        predictions, tokens, capped = run(model, rows, args, key)
        line = f'{model} | {len(predictions)}/{len(rows)}'
        if refs and predictions:
            m = scoring_v2.score(predictions, [r for r in refs if r['id'] in predictions])
            line += (f" | {m['micro_cer']:.3f} | {m['draft_micro_cer']:.3f} | {m['slot_restoration_rate'] or 0:.2f}"
                     f" | {m['harmful_edit_rate'] or 0:.3f} | {m['clean_change_rate'] or 0:.2f}")
        print(f'{line} | {tokens} | {capped}', flush=True)


if __name__ == '__main__':
    main()
