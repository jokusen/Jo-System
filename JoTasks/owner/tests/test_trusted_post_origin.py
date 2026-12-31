"""Trusted deployed JoControl write origins; no Host/Origin self-approval."""
from email.message import Message
import unittest
from unittest.mock import Mock

import jotasks


class TrustedPostOriginTests(unittest.TestCase):
    def headers(self, host, origin, *, json_api=False):
        h = Message()
        if host is not None:
            h.add_header('Host', host)
        if origin is not None:
            h.add_header('Origin', origin)
        if json_api:
            h.add_header('X-JoTasks', '1')
        return h

    def test_real_certificate_hosts_are_exactly_allowed(self):
        self.assertEqual(jotasks.TRUSTED_POST_HOSTS,
                         {'127.0.0.1:8782', 'localhost:8782'})
        for host in jotasks.TRUSTED_POST_HOSTS:
            with self.subTest(host=host):
                self.assertTrue(jotasks.trusted_https_post_origin(
                    self.headers(host, 'https://' + host)))

    def test_matching_host_and_origin_is_not_enough(self):
        for host in ('attacker.example:8782', 'jo-operator:8782',
                     '127.0.0.2:8782', 'localhost.invalid:8782',
                     '192.0.2.11:8782', 'localhost:9999',
                     'localhost:8782.evil.test',
                     'localhost.:8782'):
            with self.subTest(host=host):
                self.assertFalse(jotasks.trusted_https_post_origin(
                    self.headers(host, 'https://' + host)))

    def test_mismatches_absent_scheme_and_duplicate_fields_rejected(self):
        good = 'localhost:8782'
        for host, origin in ((good, None), (None, 'https://' + good),
                             (good, 'http://' + good),
                             (good, 'https://127.0.0.1:8782'),
                             (good, 'https://' + good + '/'),
                             (good, 'null'), ('', ''), (None, None)):
            with self.subTest(host=host, origin=origin):
                self.assertFalse(jotasks.trusted_https_post_origin(
                    self.headers(host, origin)))
        for duplicate in ('Host', 'Origin'):
            h = self.headers(good, 'https://' + good)
            h.add_header(duplicate, h[duplicate])
            self.assertFalse(jotasks.trusted_https_post_origin(h))

    def test_json_mutations_require_static_allowlist_and_custom_header(self):
        handler = object.__new__(jotasks.Handler)
        handler.headers = self.headers('attacker.example:8782',
                                       'https://attacker.example:8782',
                                       json_api=True)
        self.assertFalse(handler.check_origin())
        handler.headers = self.headers('localhost:8782',
                                       'https://localhost:8782')
        self.assertFalse(handler.check_origin())
        handler.headers.add_header('X-JoTasks', '1')
        self.assertTrue(handler.check_origin())

    def test_forged_origin_is_denied_before_session_or_database_read(self):
        handler = object.__new__(jotasks.Handler)
        handler.headers = self.headers('attacker.example:8782',
                                       'https://attacker.example:8782')
        handler.path = '/development/handoff/start'
        handler.authorized = Mock(side_effect=AssertionError('never authorize'))
        handler.reply = Mock()
        handler.development_post(handler.path)
        handler.reply.assert_called_once_with(403, {'error': 'Ursprungsschutz'})
        handler.authorized.assert_not_called()

    def test_forged_json_login_is_denied_before_password_check(self):
        handler = object.__new__(jotasks.Handler)
        handler.headers = self.headers('attacker.example:8782',
                                       'https://attacker.example:8782',
                                       json_api=True)
        handler.path = '/api/login'
        handler.reply = Mock()
        handler.do_POST()
        handler.reply.assert_called_once_with(403, {'error': 'Ursprungsschutz'})


if __name__ == '__main__':
    unittest.main()
