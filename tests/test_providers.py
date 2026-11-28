import os, time, unittest
from unittest.mock import patch, MagicMock
from urllib.parse import urlparse, parse_qs
import test_workflows as workflows
PW=workflows.PW
from core import db, one, run
import integrations

class ProviderTests(unittest.TestCase):
    setUp=workflows.LibraryWorkflows.setUp
    tearDown=workflows.LibraryWorkflows.tearDown
    verified_signup=workflows.LibraryWorkflows.verified_signup
    post=workflows.LibraryWorkflows.post
    student_login=workflows.LibraryWorkflows.student_login
    def test_google_link_and_sign_in(self):
        self.student_login()
        with patch.dict(os.environ,{'GOOGLE_CLIENT_ID':'test-client','GOOGLE_CLIENT_SECRET':'test-secret'}):
            for flow in ['link','login']:
                res=self.client.get('/auth/google/start')
                state=parse_qs(urlparse(res.location).query)['state'][0]
                with patch.object(integrations,'external',side_effect=[{'access_token':'mock'},{'sub':'google-student','email':'student@example.org','email_verified':True}]):
                    res=self.client.get('/auth/google/callback',query_string={'state':state,'code':'test-code'})
                self.assertEqual(res.location,'/account')
                self.assertEqual(self.client.get('/account').status_code,200)
                self.post(self.client,'/logout')
            self.assertEqual(self.client.get('/auth/google/callback?state=wrong&code=z').status_code,403)
    def test_administrator_sms(self):
        with patch.object(integrations,'phone_for',return_value='+10000000000'),patch.object(integrations,'twilio',side_effect=[{'status':'pending'},{'status':'approved'}]):
            res=self.post(self.admin_client,'/admin/login',{'email':'editor@example.org','password':PW})
            self.assertEqual(res.location,'/auth/phone')
            self.assertEqual(self.admin_client.get('/admin').status_code,302)
            self.assertEqual(self.post(self.admin_client,'/auth/phone',{'code':'123456'}).location,'/admin')
            self.assertEqual(self.admin_client.get('/admin').status_code,200)
    def test_notification_opt_in_delivery(self):
        self.student_login()
        run("UPDATE users SET notify=1 WHERE email='student@example.org'")
        run("INSERT INTO announcements(title,body) VALUES('Upcoming exam','Read the revision notes.')")
        db().commit()
        with patch.dict(os.environ,{'SMTP_HOST':'smtp.example.org','MAIL_FROM':'folio@example.org'}),patch.object(integrations.smtplib,'SMTP') as smtp:
            integrations.send_announcements()
            integrations.send_announcements()
            self.assertEqual(smtp.return_value.__enter__.return_value.send_message.call_count,1)
        self.assertEqual(one("SELECT count(*) FROM deliveries WHERE state='sent'")[0],1)

