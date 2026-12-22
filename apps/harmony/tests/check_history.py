"""Upgrade response sequences. The final GET is from a newly mounted Login, not another sign-in."""
import unittest

from rollout import history


BEFORE=['low GET open 200','low GET open 200','low GET me 200','low POST login 200','low GET me 200']
HIGH=['high GET me 426','high POST logout 200','high GET open 426']
AFTER=['low GET open 200','low GET open 200','low POST login 200','low GET me 200']
END='low POST logout 200'
OPEN='low GET open 200'


def check(lines):
    return history(''.join('ROLLOUT '+s+'\n' for s in lines))


class Responses(unittest.TestCase):
    def test_fixture(self):
        lines=BEFORE+HIGH+AFTER+[END,END]
        self.assertEqual(check(lines),lines)

    def test_observed_login_page_status(self):
        lines=BEFORE+HIGH+AFTER+[END,OPEN,END]
        self.assertEqual(check(lines),lines)

    def test_missing_or_extra_exit(self):
        for tail in [[END],[OPEN,END],[END,OPEN],[END,END,END]]:
            with self.subTest(tail=tail),self.assertRaises(ValueError):
                check(BEFORE+HIGH+AFTER+tail)

    def test_wrong_status_or_action(self):
        for extra in ['low POST login 200','low GET me 200','low GET open 426','low GET open 500']:
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                check(BEFORE+HIGH+AFTER+[END,extra,END])

    def test_repeated_status_or_late_read(self):
        for tail in [[END,OPEN,OPEN,END],[END,END,OPEN]]:
            with self.subTest(tail=tail),self.assertRaises(ValueError):
                check(BEFORE+HIGH+AFTER+tail)

    def test_duplicate_upgrade_or_missing_signin(self):
        for lines in [BEFORE+HIGH+HIGH+AFTER,BEFORE+HIGH+AFTER[:-2],BEFORE[2:]+HIGH+AFTER]:
            with self.subTest(lines=lines),self.assertRaises(ValueError):
                check(lines+[END,OPEN,END])


if __name__=='__main__':
    unittest.main()
