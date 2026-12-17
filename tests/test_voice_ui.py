"""Call bar motion: the orb morph and the title rescramble. No display required."""
import unittest

from relay.ui.fx import Blend, orb_weights, scramble_text


class BlendTests(unittest.TestCase):

    def test_settles_on_target_with_eased_midpoint(self):
        b = Blend((0,0),duration=.4)
        self.assertTrue(b.retarget((1,0),10))
        self.assertEqual(b.value(10),(0,0))
        self.assertAlmostEqual(b.value(10.2)[0],.5)
        self.assertLess(b.value(10.05)[0],.05/.4)  # eases in
        self.assertEqual(b.value(10.4),(1,0))
        self.assertFalse(b.active(10.4))
        self.assertFalse(b.retarget((1,0),11))

    def test_reversal_continues_from_the_current_position(self):
        b = Blend((0,),duration=.4)
        b.retarget((1,),0)
        mid = b.value(.1)[0]
        b.retarget((0,),.1)
        self.assertAlmostEqual(b.value(.1)[0],mid)
        self.assertTrue(b.active(.2))
        self.assertEqual(b.value(.5),(0,))

    def test_without_animation_jumps(self):
        b = Blend((0,))
        b.retarget((1,),0,animate=False)
        self.assertEqual(b.value(0),(1,))
        self.assertFalse(b.active(0))

    def test_every_call_state_has_convex_weights(self):
        for state in ('Listening','Mic on','Speaking','Thinking','Connecting','Heard','Live',
                      'Muted','Check mic','Muting…',None):
            w = orb_weights(state)
            self.assertEqual(len(w),4)
            self.assertLessEqual(sum(w),1)
        self.assertEqual(orb_weights('Speaking')[0],1)
        self.assertEqual(orb_weights('Listening'),(0,0,0,0))


class ScrambleTests(unittest.TestCase):

    def pick(self,target):
        return '#'

    def test_ends_and_starts_exactly(self):
        self.assertEqual(scramble_text('Listening','Speaking',0,self.pick),'Listening')
        self.assertEqual(scramble_text('Listening','Speaking',1,self.pick),'Speaking')

    def test_letters_settle_left_to_right(self):
        old,new = 'Listening','Speaking'
        settled = []
        for i in range(1,20):
            frame = scramble_text(old,new,i/20,self.pick)
            done = 0
            while done<min(len(frame),len(new)) and frame[done]==new[done]:
                done += 1
            settled.append(done)
        self.assertEqual(settled,sorted(settled))
        self.assertGreater(settled[-1],settled[0])

    def test_length_eases_between_words(self):
        old,new = 'Muted on switch','Heard you'
        sizes = [len(scramble_text(old,new,i/20,self.pick)) for i in range(21)]
        self.assertEqual(sizes[0],len(old))
        self.assertEqual(sizes[-1],len(new))
        self.assertEqual(sizes,sorted(sizes,reverse=True))
        grow = [len(scramble_text('Heard you','Voice connected',i/20,self.pick)) for i in range(21)]
        self.assertEqual(grow,sorted(grow))

    def test_spaces_stay_spaces_while_scrambling(self):
        frame = scramble_text('Listening','Heard you',.5,self.pick)
        if len(frame)>5:
            self.assertEqual(frame[5],' ')
        self.assertTrue(all(c in '# ' or c in 'Heard you' for c in frame))


if __name__ == '__main__':
    unittest.main()
