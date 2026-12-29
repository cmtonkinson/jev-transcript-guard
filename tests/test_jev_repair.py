import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(__file__), '..', 'scripts', 'jev-repair.py')


def entry(uuid, parent, kind, msg_id=None, content=None, ts='t0'):
    message = {'content': content if content is not None else [{'type': 'text', 'text': uuid}]}
    if msg_id:
        message['id'] = msg_id
    return {'type': kind, 'uuid': uuid, 'parentUuid': parent, 'timestamp': ts, 'message': message}


def advisor(srv_id):
    return [{'type': 'server_tool_use', 'id': srv_id, 'name': 'advisor', 'input': {}}]


# Before the marker: the original turn. After it: the compacter's kept copies, damaged three ways.
ORIGINAL_CALL = entry('o1', None, 'assistant', 'msg_A', advisor('srv_1'), ts='t1')
ORIGINAL_RESULT = entry('o2', 'o1', 'user', content=[{'type': 'tool_result', 'tool_use_id': 'srv_1'}], ts='t2')
BOUNDARY = {'type': 'system', 'subtype': 'compact_boundary', 'uuid': 'b', 'parentUuid': None}
KEPT_CALL = entry('k1', 'b', 'assistant', 'msg_A', advisor('srv_1'), ts='t1')
KEPT_CALL_AGAIN = entry('k2', 'k1', 'assistant', 'msg_A', advisor('srv_1'), ts='t1')
KEPT_RESULT = entry('k3', 'o1', 'user', content=[{'type': 'tool_result', 'tool_use_id': 'srv_1'}], ts='t2')
AFTER_AGAIN = entry('k4', 'k2', 'assistant', 'msg_B', ts='t3')
DAMAGED = [ORIGINAL_CALL, ORIGINAL_RESULT, BOUNDARY, KEPT_CALL, KEPT_CALL_AGAIN, KEPT_RESULT, AFTER_AGAIN]


def write(path, records, tail=''):
    with open(path, 'w') as f:
        f.write('\n'.join(json.dumps(r) for r in records) + '\n' + tail)


def run(*args):
    out = subprocess.run([sys.executable, '-I', SCRIPT, *args], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def read(path):
    with open(path) as f:
        return [json.loads(line) for line in f.read().split('\n') if line.strip()]


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, 'session.jsonl')

    def tearDown(self):
        self.dir.cleanup()

    def test_repairs_each_kind_of_damage(self):
        write(self.path, DAMAGED)
        counts = run('--in-place', self.path)
        self.assertEqual(counts, {'changed': True, 'dropped_copies': 1, 'relinked_after_drop': 1,
                                  'cross_links_fixed': 1, 'cross_links_unmatched': 0, 'renamed_pre_ids': 1})
        by_uuid = {r['uuid']: r for r in read(self.path)}
        self.assertNotIn('k2', by_uuid)
        self.assertEqual(by_uuid['k4']['parentUuid'], 'k1')
        self.assertEqual(by_uuid['k3']['parentUuid'], 'k1')
        self.assertEqual(by_uuid['o1']['message']['id'], 'msg_A_precompact')
        self.assertEqual(by_uuid['k1']['message']['id'], 'msg_A')
        self.assertTrue(os.path.exists(self.path + '.bak-jev-repair'))

    def test_second_run_changes_nothing(self):
        write(self.path, DAMAGED)
        run('--in-place', self.path)
        with open(self.path) as f:
            once = f.read()
        self.assertFalse(run('--in-place', self.path)['changed'])
        with open(self.path) as f:
            self.assertEqual(f.read(), once)

    def test_healthy_file_is_not_written(self):
        write(self.path, [ORIGINAL_CALL, ORIGINAL_RESULT])
        before = os.stat(self.path).st_mtime_ns
        self.assertFalse(run('--in-place', self.path)['changed'])
        self.assertEqual(os.stat(self.path).st_mtime_ns, before)
        self.assertFalse(os.path.exists(self.path + '.bak-jev-repair'))

    def test_in_place_keeps_the_file_an_appender_holds_open(self):
        write(self.path, DAMAGED)
        inode = os.stat(self.path).st_ino
        with open(self.path, 'a') as appender:
            run('--in-place', self.path)
            appender.write(json.dumps(entry('k5', 'k4', 'user', ts='t4')) + '\n')
        self.assertEqual(os.stat(self.path).st_ino, inode)
        records = read(self.path)
        self.assertEqual(records[-1]['uuid'], 'k5')
        self.assertNotIn('k2', [r.get('uuid') for r in records])

    def test_keeps_lf_line_endings(self):
        write(self.path, DAMAGED)
        run('--in-place', self.path)
        with open(self.path, 'rb') as f:
            self.assertNotIn(b'\r\n', f.read())

    def test_keeps_a_partly_written_last_line(self):
        write(self.path, DAMAGED, tail='{"type":"assistant","uu')
        run('--in-place', self.path)
        with open(self.path) as f:
            self.assertTrue(f.read().endswith('\n{"type":"assistant","uu'))


if __name__ == '__main__':
    unittest.main()
