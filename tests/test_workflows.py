import io, os, re, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sandbox=tempfile.TemporaryDirectory()
os.environ['FOLIO_DATA']=sandbox.name
os.environ['MAIL_MODE']='console'
os.environ['HTTPS']='0'
import app as site
from core import app, db, one, run
from werkzeug.security import generate_password_hash
PW='long-test-password-7302'

class LibraryWorkflows(unittest.TestCase):
    def setUp(self):
        app.testing=True
        self.ctx=app.app_context()
        self.ctx.push()
        for table in ('audit','seen','announcements','feedback','history','bookmarks','events','resources','files','tokens','users','groups','attempts','settings'):
            run('DELETE FROM '+table)
        db().commit()
        site.seed()
        self.client=app.test_client()
        self.admin_client=app.test_client()
        self.staff=run("INSERT INTO users(name,email,password,role,verified) VALUES('Editor','editor@example.org',?,'admin',1)",(generate_password_hash(PW),)).lastrowid
        db().commit()
    def test_promoted_account_can_finish_verification(self):
        self.staff_login()
        key=run("INSERT INTO users(name,email,password,verified) VALUES('New','new@example.org',?,0)",(generate_password_hash(PW),)).lastrowid
        db().commit()
        self.post(self.admin_client,'/admin/users',{'id':key,'action':'admin'})
        with patch('mail_transport.send') as sender:
            result=self.post(self.client,'/admin/login',{'email':'new@example.org','password':PW})
            self.assertEqual(result.location,'/verify-email')
            code=re.search(r'Verification code: ([0-9]{6})',sender.call_args.args[0].get_content())[1]
        self.assertEqual(self.post(self.client,'/verify-email',{'code':code}).location,'/admin/login')
        self.assertEqual(self.client.get('/admin').status_code,302)
        with patch.dict(os.environ,{'LOCAL_ADMIN_PASSWORD_LOGIN':'1'}):
            self.post(self.client,'/admin/login',{'email':'new@example.org','password':PW})
        self.assertEqual(self.client.get('/admin').status_code,200)

    def test_direct_local_admin_login(self):
        with patch.dict(os.environ,{'LOCAL_ADMIN_PASSWORD_LOGIN':'1'}), patch('auth.mail') as mail:
            self.student_login()
            self.assertEqual(self.post(self.client,'/admin/login',{'email':'student@example.org','password':PW}).status_code,401)
            self.assertEqual(self.post(self.admin_client,'/admin/login',{'email':'editor@example.org','password':PW}).location,'/')
            self.assertEqual(self.admin_client.get('/admin').status_code,200)
            mail.assert_not_called()
    def verify_reset(self,client,email,new_password):
        with patch('mail_transport.send') as sender:
            result=self.post(client,'/forgot',{'email':email,'password':new_password})
            self.assertEqual(result.location,'/forgot/verify')
            msg=sender.call_args.args[0]
            self.assertEqual(msg['To'],email)
            code=re.search(r'Password reset code: ([0-9]{6})',msg.get_content())[1]
            self.post(client,'/forgot/verify',{'code':'wrong'})
            self.assertEqual(self.post(self.admin_client,'/login',{'email':email,'password':new_password}).status_code,401)
            self.assertEqual(self.post(client,'/forgot/verify',{'code':code}).location,'/login')
            self.assertEqual(self.post(client,'/forgot/verify',{'code':code}).location,'/forgot')
    def test_homepage_subject_customization(self):
        self.assertNotIn(b'Customize subjects',self.client.get('/').data)
        self.assertEqual(self.post(self.client,'/admin/home-subjects',{'heading':'X'}).status_code,401)
        self.staff_login()
        result=self.post(self.admin_client,'/admin/home-subjects',{'heading':'Find a subject','id':'1','order_1':'5'})
        self.assertEqual(result.status_code,302)
        page=self.client.get('/').data
        self.assertIn(b'Find a subject',page)
        self.assertNotIn(b'href="/browse?subject=1"',page)
        self.assertIn(b'Mathematics',self.client.get('/categories').data)
    def test_repair_post_with_workshop_files(self):
        self.staff_login()
        form={'title':'Charging diagnosis','model':'BenchModel','board':'BenchBoard',
              'video':'https://youtu.be/abcdefghijk','status':'published','download':'1',
              'attachments':(io.BytesIO(b'pin,volts\n1,5'),'rails.csv'),'preview':'1'}
        result=self.post(self.admin_client,'/admin/upload',form)
        post=one("SELECT * FROM resources WHERE title='Charging diagnosis'")
        self.assertEqual(result.location,'/resource/'+str(post['id']))
        detail=self.client.get(result.location)
        self.assertIn(b'rails.csv',detail.data)
        self.assertIn(b'youtube-nocookie.com/embed/abcdefghijk',detail.data)
        self.assertIn(b'Charging diagnosis',self.client.get('/browse?q=BenchBoard').data)
        key=one('SELECT id FROM attachments WHERE resource=?',(post['id'],))[0]
        url=result.location+'/attachment/'+str(key)
        self.assertEqual(self.client.get(url).data,b'pin,volts\n1,5')
        run('UPDATE resources SET member_download=1 WHERE id=?',(post['id'],))
        db().commit()
        self.assertEqual(self.client.get(url).status_code,401)

    def test_simplified_upload_fields(self):
        self.staff_login()
        upload=self.admin_client.get('/admin/upload').data
        edit=self.admin_client.get('/admin/edit/1').data
        for field in ('type','chapter','branch','year','semester','course'):
            name=f'name="{field}"'.encode()
            self.assertNotIn(name,upload)
            self.assertIn(name,edit)
        self.assertIn(b'name="subject"',upload)
        self.assertIn(b'Manage subject',upload)
        self.assertIn(b'name="category"',upload)
        self.assertIn(b'name="tags"',upload)
    def test_delete_homepage_subject(self):
        self.staff_login()
        key=run("INSERT INTO groups(name,kind) VALUES('Unused subject','subject')").lastrowid
        db().commit()
        self.assertEqual(self.post(self.admin_client,'/admin/home-subjects',{'delete_subject':str(key)}).status_code,302)
        self.assertIsNone(one('SELECT id FROM groups WHERE id=?',(key,)))
        self.post(self.admin_client,'/admin/home-subjects',{'delete_subject':'1'})
        self.assertIsNotNone(one('SELECT id FROM groups WHERE id=1'))
    def test_inline_upload_groups(self):
        self.staff_login()
        for kind in ('category','subject'):
            path='/admin/upload/groups/'+kind
            self.assertEqual(self.post(self.client,path,{'action':'add','name':'Example'}).status_code,401)
            item=self.post(self.admin_client,path,{'action':'add','name':'Example'}).json
            again=self.post(self.admin_client,path,{'action':'add','name':'example'}).json
            self.assertEqual(again,item)
            self.assertEqual(self.post(self.admin_client,path,{'action':'delete','id':item['id']}).status_code,200)
            used=one('SELECT '+kind+' FROM resources LIMIT 1')[0]
            self.assertEqual(self.post(self.admin_client,path,{'action':'delete','id':used}).status_code,409)
    def test_group_delete_preserves_linked_pdf(self):
        self.staff_login()
        review=self.post(self.admin_client,'/admin/groups',{'id':1,'action':'delete'})
        self.assertIn(b'Delete subject and keep PDFs',review.data)
        before=one('SELECT id,file,status FROM resources WHERE subject=1')
        self.assertEqual(self.post(self.admin_client,'/admin/groups',{'id':1,'action':'detach-delete'}).status_code,302)
        after=one('SELECT subject,file,status FROM resources WHERE id=?',(before['id'],))
        self.assertIsNone(after['subject'])
        self.assertEqual(tuple(after)[1:],tuple(before)[1:])
    def tearDown(self): self.ctx.pop()
    def test_registration_requires_email_code(self):
        with patch('mail_transport.send') as sender:
            self.assertEqual(self.post(self.client,'/register',{'email':'reader@example.org','password':PW,'terms':'1'}).status_code,400)
            res=self.post(self.client,'/register',{'name':'Asha Rao','email':'reader@example.org','password':PW,'terms':'1'})
            self.assertEqual(res.location,'/verify-email')
            self.assertEqual(one('SELECT name FROM users WHERE email=?',('reader@example.org',))[0],'Asha Rao')
            self.assertEqual(self.client.get('/account').status_code,302)
            msg=sender.call_args.args[0]
            self.assertEqual(msg['To'],'reader@example.org')
            code=re.search(r'Verification code: ([0-9]{6})',msg.get_content())[1]
            self.assertNotIn(code.encode(),self.client.get('/verify-email').data)
            self.post(self.client,'/verify-email',{'code':'wrong'})
            self.assertEqual(self.client.get('/account').status_code,302)
            self.assertEqual(self.post(self.client,'/verify-email',{'code':code}).location,'/account')

    def verified_signup(self,client,path,data):
        with patch('mail_transport.send') as sender:
            self.post(client,path,data)
            code=re.search(r'Verification code: ([0-9]{6})',sender.call_args.args[0].get_content())[1]
            return self.post(client,'/verify-email',{'code':code})
    def post(self,client,path,data=None,**options):
        client.get('/')
        with client.session_transaction() as session: csrf=session['csrf']
        return client.post(path,data={'csrf':csrf,**(data or {})},**options)
    def staff_login(self):
        out=io.StringIO()
        with patch('sys.stdout',out):
            self.assertEqual(self.post(self.admin_client,'/admin/login',{'email':'editor@example.org','password':PW}).status_code,302)
        token=one("SELECT hash FROM tokens WHERE purpose='mfa'")
        self.assertIsNotNone(token)
        link=re.search(r'/auth/mfa/[A-Za-z0-9_-]+',out.getvalue())[0]
        self.assertEqual(self.post(self.client,link).status_code,403)
        self.assertEqual(self.post(self.admin_client,link).location,'/admin')
    def test_admin_confirmation_in_another_browser(self):
        out=io.StringIO()
        with patch('sys.stdout',out):
            self.post(self.admin_client,'/admin/login',{'email':'editor@example.org','password':PW})
        link=re.search(r'/auth/mfa/[A-Za-z0-9_-]+',out.getvalue())[0]
        self.assertIn(b'Administrator password',self.client.get(link).data)
        self.assertEqual(self.post(self.client,link,{'password':'incorrect'}).status_code,403)
        self.assertEqual(self.post(self.client,link,{'password':PW}).location,'/admin')
        self.assertEqual(self.client.get('/admin').status_code,200)
        self.assertEqual(self.admin_client.get(link).status_code,410)
    def student_login(self):
        out=io.StringIO()
        with patch('sys.stdout',out):
            self.assertEqual(self.verified_signup(self.client,'/register',{'name':'Test Student','email':'student@example.org','password':PW,'confirm':PW,'terms':'1','role':'admin'}).status_code,302)
        self.assertEqual(self.client.get('/account').status_code,200)
        self.post(self.client,'/logout')
        self.assertEqual(self.post(self.client,'/login',{'email':'student@example.org','password':PW}).location,'/account')
    def test_accounts_reset_permissions_history(self):
        self.student_login()
        self.assertEqual(one("SELECT role FROM users WHERE email='student@example.org'")[0],'student')
        self.assertEqual(self.client.get('/admin').status_code,403)
        self.assertEqual(self.post(self.client,'/admin/upload',{}).status_code,403)
        self.assertEqual(self.client.get('/reader/1').status_code,200)
        self.assertEqual(self.post(self.client,'/position/1',{'page':2}).status_code,204)
        self.assertEqual(self.post(self.client,'/bookmark/1').status_code,302)
        with self.client.get('/file/1') as res: self.assertTrue(res.data.startswith(b'%PDF-'))
        self.assertIn(b'Differential Calculus',self.client.get('/account').data)
        self.assertEqual(one('SELECT page FROM history')[0],2)
        self.verify_reset(self.client,'student@example.org',PW+'!')
        self.assertEqual(self.client.get('/account').status_code,302)
        self.assertEqual(self.post(self.client,'/login',{'email':'student@example.org','password':PW+'!'}).status_code,302)
    def test_content_lifecycle(self):
        self.staff_login()
        pdf=(ROOT/'seed/calculus.pdf').read_bytes().replace(b'%%EOF',b'%original copy\n%%EOF')
        def upload(path,status='draft',data=pdf):
            return self.post(self.admin_client,path,{'title':'Integration specimen','status':status,'visibility':'public','pdf':(io.BytesIO(data),'specimen.pdf'),'download':'1'})
        self.assertEqual(upload('/admin/upload').status_code,302)
        i=one("SELECT id FROM resources WHERE title='Integration specimen'")[0]
        self.assertEqual(self.client.get(f'/resource/{i}').status_code,404)
        self.assertEqual(upload('/admin/upload').status_code,409)
        self.assertEqual(upload('/admin/upload',data=b'invalid').status_code,400)
        self.assertEqual(upload(f'/admin/edit/{i}','published',pdf+b'\n%replacement').status_code,302)
        self.assertIn(b'Integration specimen',self.client.get('/').data)
        with self.client.get(f'/file/{i}') as r: self.assertEqual(r.data,pdf+b'\n%replacement')
        self.assertEqual(self.client.get(f'/reader/{i}/page/1').status_code,200)
        self.assertTrue(self.client.get(f'/reader/{i}/text/1').json['text'])
        for state in ('archived','deleted','draft','published'):
            self.assertEqual(self.post(self.admin_client,f'/admin/state/{i}',{'status':state}).status_code,302)
            self.assertEqual(self.client.get(f'/resource/{i}').status_code,200 if state=='published' else 404)
        self.post(self.admin_client,f'/admin/edit/{i}',{'title':'Restricted','visibility':'private','status':'published'})
        for url in [f'/resource/{i}',f'/file/{i}',f'/cover/{i}',f'/reader/{i}/page/1']: self.assertEqual(self.client.get(url).status_code,404)
    def test_settings_search_admin_forms(self):
        self.staff_login()
        for url in ['/', '/browse','/categories','/about','/contact','/terms','/privacy','/login','/register','/forgot','/resource/2','/reader/2','/sitemap.xml','/robots.txt']:
            self.assertEqual(self.client.get(url).status_code,200,url)
        for section,_ in site.manage.NAV:
            self.assertEqual(self.admin_client.get('/admin/'+section if section!='overview' else '/admin').status_code,200,section)
        self.assertEqual(self.admin_client.get('/admin/edit/1').status_code,200)
        self.assertEqual(self.client.get('/suggest?q=calculus').json[0]['id'],1)
        self.assertIn(b'Differential Calculus',self.client.get('/browse?q=derivatives').data)
        self.assertNotIn(b'Chemical Equilibrium',self.client.get('/browse?subject=1').data)
        self.assertEqual(self.admin_client.post('/admin/security',data={}).status_code,403)
        self.assertEqual(self.post(self.admin_client,'/admin/security',{}).status_code,302)
        self.assertEqual(self.client.get('/reader/1').status_code,401)
        self.assertEqual(self.client.get('/file/1').status_code,403)
        self.assertEqual(self.client.get('/reader/1/text/1').status_code,401)
        self.assertEqual(one("SELECT value FROM settings WHERE name='downloads'")[0],'0')
        self.assertEqual(self.post(self.admin_client,'/admin/announcements',{'title':'Exam update','body':'New materials are available.'}).status_code,302)
        self.assertIn(b'Exam update',self.client.get('/').data)
    def test_backup_and_suspension(self):
        self.student_login()
        self.staff_login()
        i=one("SELECT id FROM users WHERE role='student'")[0]
        self.assertEqual(self.post(self.admin_client,'/admin/users',{'action':'suspended','id':i}).status_code,302)
        self.assertEqual(self.client.get('/account').status_code,302)
        with tempfile.TemporaryDirectory() as dest:
            snapshot=Path(dest)/'restore'
            site.backup(snapshot)
            self.assertTrue((snapshot/'COMPLETE').is_file())
            self.assertEqual(len(list((snapshot/'files').glob('*.pdf'))),6)
if __name__=='__main__': unittest.main()

