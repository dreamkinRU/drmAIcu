# -*- coding: utf-8 -*-
"""drmaicu CLI — точка входа командной строки drmAIcu.

- `drmaicu usage` — таблица quota-ledger (core/quota, R-171 lane48 issue #197): строки
  usage(provider, model, window, used_tokens, used_requests, reset_at) + сводка day-limit/hard-stop;
- `drmaicu usage --csv [PATH|-]` — CSV-экспорт (в файл или stdout);
- `--base DIR` / env DRMAICU_BASE — корень проекта (по умолчанию корень репозитория).

Запуск: `python cli.py usage [--csv out.csv]` (или `python -m cli usage`). Stdlib-only.
Ledger в <base>/data/quota/ledger.db; при corrupt БД — status UNAVAILABLE, exit code 3 (fail-closed, без падения).
"""
import argparse
import os
import sys
from datetime import datetime, timezone


def _default_base():
    return os.environ.get('DRMAICU_BASE') or os.path.dirname(os.path.abspath(__file__))


def build_parser():
    p = argparse.ArgumentParser(prog='drmaicu', description='drmAIcu CLI (local-first AI assistant)')
    sub = p.add_subparsers(dest='command')
    u = sub.add_parser('usage', help='quota ledger (R-171): таблица usage + day-limit summary; --csv для экспорта')
    u.add_argument('--csv', nargs='?', const='-', default=None, metavar='PATH',
                   help='CSV-экспорт строк ledger: путь к файлу или "-" (stdout)')
    u.add_argument('--base', default=None, help='корень проекта (default: корень репо / DRMAICU_BASE)')
    u.add_argument('--limit', type=int, default=200, help='max строк ledger (default 200)')
    u.add_argument('--provider', default='', help='фильтр по провайдеру')
    return p


def _fmt_ts(ts):
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError, OSError):
        return str(ts or '')


def cmd_usage(args):
    base = os.path.abspath(args.base) if args.base else _default_base()
    sys.path.insert(0, base)
    from core.quota import configure, get_ledger
    configure(base)
    led = get_ledger()
    st = led.status()
    summ = led.summary(provider=args.provider or None)
    rows = led.ledger_rows(limit=args.limit, provider=args.provider or None)['rows']
    if args.csv is not None:
        csv_text = led.to_csv(rows)
        if args.csv == '-':
            sys.stdout.write(csv_text)
        else:
            with open(args.csv, 'w', newline='', encoding='utf-8') as f:
                f.write(csv_text)
            print('CSV: %s (%d строк)' % (args.csv, len(rows)))
        print('status: %s %s' % (st['status'], st['error']))
        return 0 if st['status'] == 'OK' else 3
    print('quota ledger: %s (schema_version=%s, owner=%s)' % (st['db'], st['schema_version'], st['owner']))
    print('status: %s %s' % (st['status'], st['error']))
    print('')
    header = ('provider', 'model', 'window', 'used_tokens', 'used_requests', 'reset_at')
    widths = [max(8, max([len(header[i])] + [len(str(r.get(header[i], ''))) for r in rows]) if rows else len(header[i]))
              for i in range(len(header))]
    widths[5] = max(widths[5], 20)

    def _row(vals):
        cells = []
        for i, v in enumerate(vals):
            s = str(v)
            cells.append(s.ljust(widths[i]) if i < 5 else s)
        return '  '.join(cells).rstrip()

    print(_row(header))
    print(_row(['-' * w for w in widths[:5]] + ['-'] * 20))
    for r in rows:
        print(_row([r.get('provider', ''), r.get('model', ''), r.get('window', ''),
                    r.get('used_tokens', 0), r.get('used_requests', 0), _fmt_ts(r.get('reset_at'))]))
    if not rows:
        print('(нет записей)')
    print('')
    lim = summ.get('limits', {})
    print('day limits: day_tokens=%s day_requests=%s (settings.json quota.*)' % (
        lim.get('day_tokens'), lim.get('day_requests')))
    for p in summ.get('providers', []):
        flag = 'HARD-STOP(%s)' % p['reason'] if p['hard_stopped'] else 'ok'
        cd = ' cooldown_until=%s' % _fmt_ts(p['cooldown_until']) if p.get('cooldown_active') else ''
        print('  %s: day tokens=%d/%s requests=%d/%s %s%s' % (
            p['provider'], p['used_tokens_day'],
            'None' if p['day_tokens_limit'] is None else p['day_tokens_limit'],
            p['used_requests_day'],
            'None' if p['day_requests_limit'] is None else p['day_requests_limit'],
            flag, cd))
    return 0 if st['status'] == 'OK' else 3


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == 'usage':
        return cmd_usage(args)
    build_parser().print_help()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
