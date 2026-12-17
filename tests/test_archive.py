import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from relay.data.archive import Library, FORTNIGHT as F
from relay.data.chats import Chat
from dataclasses import replace


class Retention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = Library(self.root/'state')
        log = self.root/'chat.jsonl'
        log.write_text('{"type":"user","message":{"content":"please build it"}}')
        self.c = Chat('claude','example',self.root,'History',10,log)

    def sync(self,t,live=()):
        return self.lib.sync(self.root,[self.c],live,now=t+10)

    def test_aging_and_permanent_exclusion(self):
        self.assertEqual(self.sync(0)[0],[self.c])
        self.assertIn(self.c,self.sync(F)[1])
        self.assertIn(self.c,self.sync(2*F-1)[1])
        a,b,notes,warnings = self.sync(2*F)
        self.assertFalse(a or b or warnings)
        self.assertIn('please build it',notes[0].path.read_text())
        self.assertTrue(self.c.log.exists())
        self.lib = Library(self.lib.root)
        self.c = replace(self.c,updated=4*F)
        self.assertEqual(self.sync(4*F)[:3],([],{},notes))
        self.assertEqual(self.lib.sync(self.root,[])[2],notes)

    def test_grace_restore_activity_and_failure(self):
        self.assertIn(self.c,self.sync(5*F)[1])
        self.lib.change(self.c,False,now=5*F+10)
        self.assertTrue(self.sync(6*F-1)[0])
        self.lib.change(self.c,True,now=6*F)
        self.assertTrue(self.sync(6*F)[1])
        with patch.object(self.lib,'save',side_effect=OSError('full')):
            result = self.sync(7*F)
            self.assertTrue(result[1] and result[3])
        self.assertTrue(self.sync(7*F,[self.c.key])[0])
        self.lib.change(self.c,True,now=8*F)
        self.c = replace(self.c,updated=8*F+5)
        self.assertTrue(self.sync(8*F)[0])


class ProjectColors(unittest.TestCase):
    def test_persistent_custom_colors(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lib = Library(root)
            self.assertNotEqual(lib.accent(root/'a'),lib.accent(root/'b'))
            lib.accent(root/'a','#56789a')
            self.assertEqual(Library(root).accent(root/'a'),'#56789a')


class WindowAccents(unittest.TestCase):
    def test_temporary_collision_and_exhaustion(self):
        with tempfile.TemporaryDirectory() as root:
            lib = Library(Path(root))
            project = Path(root)/'original'
            lib.accent(project,'#AABBCC')
            occupied = {'#aabbcc'}
            self.assertNotIn(lib.accent(project,occupied=occupied).lower(),occupied)
            self.assertEqual(lib.accent(project),'#AABBCC')
            for i in range(22):
                accent = lib.accent(Path(root)/str(i),occupied=occupied)
                self.assertNotIn(accent,occupied)
                occupied.add(accent)


if __name__=='__main__':
    unittest.main()
