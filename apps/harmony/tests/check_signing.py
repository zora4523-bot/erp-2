"""Test the JSON policy separately from SDK verification of an actual signed HAP."""
import unittest

from signing import accepts_release


class ProfileTests(unittest.TestCase):
    name = 'com.example.erp2'

    def report(self, kind='release', name=name, ok=True):
        return {'verifiedPassed': ok, 'content': {'type': kind, 'bundle-info': {'bundle-name': name}}}

    def test_release(self):
        self.assertTrue(accepts_release(self.report(), self.name))

    def test_reject_debug(self):
        self.assertFalse(accepts_release(self.report('debug'), self.name))

    def test_reject_other_bundle(self):
        self.assertFalse(accepts_release(self.report(name=self.name + '.lab'), self.name))

    def test_require_verified(self):
        for ok in (False, 'true', 1, None):
            self.assertFalse(accepts_release(self.report(ok=ok), self.name))

    def test_fail_on_unknown_structure(self):
        for value in (None, [], self.report()['content'], {'verifiedPassed': True, 'content': 'release'},
                      {'verifiedPassed': True, 'content': {'type': 'release', 'bundle-info': []}}):
            self.assertFalse(accepts_release(value, self.name))


if __name__ == '__main__':
    unittest.main()
