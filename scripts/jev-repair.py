"""Repair a Claude Code transcript damaged by optim-jev's compacter.

Usage:
  jev-repair.py SRC DST        write the repaired copy to DST
  jev-repair.py --in-place SRC repair SRC itself, only when it needs it

Prints one JSON line of counts; "changed" says whether anything was repaired.

Everything after the last compaction marker is what the compacter kept. Repairs:
- a repeated exact copy of an assistant entry is dropped, and entries that
  pointed at it point at its parent;
- an entry pointing at an entry before the marker points at the kept copy;
- an entry before the marker whose message.id recurs after it gets the suffix
  `_precompact`, so Claude Code's resume does not merge the two.

In place, the file is rewritten through the same inode (truncate and write), so a
running session that appends to it keeps writing to it; the old content is kept
at SRC.bak-jev-repair first.
"""
import json
import shutil
import sys


def repair(raw_lines):
    recs = [json.loads(line) if line else None for line in raw_lines]
    boundaries = [i for i, r in enumerate(recs) if r and r.get('subtype') == 'compact_boundary']
    counts = {'dropped_copies': 0, 'relinked_after_drop': 0, 'cross_links_fixed': 0,
              'cross_links_unmatched': 0, 'renamed_pre_ids': 0}
    if not boundaries:
        return raw_lines, counts
    b = boundaries[-1]

    def key(r):
        return (r.get('type'), r.get('timestamp'),
                json.dumps(r.get('message', {}).get('content'), sort_keys=True))

    dirty = set()
    seen, drop = set(), {}
    for i in range(b + 1, len(recs)):
        r = recs[i]
        if not r or r.get('type') != 'assistant':
            continue
        k = (r['message'].get('id'), json.dumps(r['message'].get('content'), sort_keys=True))
        if k in seen:
            drop[r['uuid']] = r.get('parentUuid')
        else:
            seen.add(k)

    def resolve(u):
        while u in drop:
            u = drop[u]
        return u

    line = {r['uuid']: i for i, r in enumerate(recs) if r and r.get('uuid')}
    pre = {key(r): r['uuid'] for i, r in enumerate(recs) if r and i < b and r.get('uuid')}
    post = {}
    for i in range(b + 1, len(recs)):
        r = recs[i]
        if r and r.get('uuid') and r['uuid'] not in drop:
            post.setdefault(key(r), r['uuid'])
    kept_copy = {pre[k]: post[k] for k in pre if k in post}
    for i in range(b + 1, len(recs)):
        r = recs[i]
        if not r or r.get('uuid') in drop:
            continue
        if r.get('parentUuid') in drop:
            r['parentUuid'] = resolve(r['parentUuid'])
            counts['relinked_after_drop'] += 1
            dirty.add(i)
        p = r.get('parentUuid')
        if p in line and line[p] < b:
            if p in kept_copy:
                r['parentUuid'] = kept_copy[p]
                counts['cross_links_fixed'] += 1
                dirty.add(i)
            else:
                counts['cross_links_unmatched'] += 1

    post_ids = {recs[i]['message']['id'] for i in range(b + 1, len(recs))
                if recs[i] and recs[i].get('type') == 'assistant'
                and recs[i].get('message', {}).get('id') and recs[i]['uuid'] not in drop}
    for i in range(b):
        r = recs[i]
        if r and r.get('type') == 'assistant' and r.get('message', {}).get('id') in post_ids:
            r['message']['id'] += '_precompact'
            counts['renamed_pre_ids'] += 1
            dirty.add(i)

    counts['dropped_copies'] = len(drop)
    out = []
    for i, (raw, r) in enumerate(zip(raw_lines, recs)):
        if r and i > b and r.get('uuid') in drop:
            continue
        out.append(json.dumps(r, ensure_ascii=False, separators=(',', ':')) if i in dirty else raw)
    return out, counts


def main(argv):
    in_place = argv[:1] == ['--in-place']
    if in_place and len(argv) == 2:
        src = dst = argv[1]
    elif not in_place and len(argv) == 2:
        src, dst = argv
    else:
        sys.exit(__doc__)
    with open(src, encoding='utf-8') as f:
        text = f.read()
    # A partly written last line (a session still appending) is kept as it is.
    raw_lines = text.split('\n')
    tail = ''
    if raw_lines and raw_lines[-1]:
        try:
            json.loads(raw_lines[-1])
        except ValueError:
            tail = raw_lines.pop()
    out, counts = repair(raw_lines)
    changed = any(counts[k] for k in ('dropped_copies', 'relinked_after_drop',
                                      'cross_links_fixed', 'renamed_pre_ids'))
    if not in_place or changed:
        new_text = '\n'.join(out + ([tail] if tail else []))
        if in_place:
            shutil.copy2(src, src + '.bak-jev-repair')
            with open(dst, 'r+', encoding='utf-8', newline='\n') as f:
                f.seek(0)
                f.write(new_text)
                f.truncate()
        else:
            with open(dst, 'w', encoding='utf-8', newline='\n') as f:
                f.write(new_text)
    print(json.dumps({'changed': changed, **counts}))


if __name__ == '__main__':
    main(sys.argv[1:])
