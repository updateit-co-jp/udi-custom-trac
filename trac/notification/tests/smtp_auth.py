# -*- coding: utf-8 -*-
#
# Copyright (C) 2015-2026 Edgewall Software
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution. The terms
# are also available at https://trac.edgewall.org/wiki/TracLicense.
#
# This software consists of voluntary contributions made by many
# individuals. For the exact contribution history, see the revision
# history and logs, available at https://trac.edgewall.org/log/.

import unittest
from unittest.mock import patch

from trac.config import ConfigurationError
from trac.notification.mail import SmtpEmailSender
from trac.test import EnvironmentStub, makeSuite


class SmtpEmailSenderTestCase(unittest.TestCase):

    def setUp(self):
        self.env = EnvironmentStub()
        self.addCleanup(self.env.reset_db)
        self.sender = SmtpEmailSender(self.env)

    def test_remote_authentication_requires_tls(self):
        self.env.config.set('notification', 'smtp_server', 'smtp.example.org')
        self.env.config.set('notification', 'smtp_user', 'trac')
        with patch('trac.notification.mail.smtplib.SMTP') as smtp:
            with self.assertRaises(ConfigurationError):
                self.sender.send('from@example.org', ['to@example.org'],
                                 'test')
            smtp.assert_not_called()

    def test_loopback_authentication_without_tls(self):
        self.env.config.set('notification', 'smtp_user', 'trac')
        with patch('trac.notification.mail.smtplib.SMTP') as smtp:
            for host in ('localhost', '127.0.0.1', '::1'):
                with self.subTest(host=host):
                    smtp.reset_mock()
                    self.env.config.set('notification', 'smtp_server', host)
                    self.sender.send('from@example.org', ['to@example.org'],
                                     'test')
                    smtp.return_value.login.assert_called_once_with('trac', '')


def test_suite():
    return makeSuite(SmtpEmailSenderTestCase)
