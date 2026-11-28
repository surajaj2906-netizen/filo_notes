"""Optional identity providers and scheduled announcement delivery."""
import base64, hashlib, hmac, json, os, secrets, smtplib, ssl, time
from email.message import EmailMessage
from urllib import request as http, parse, error
from flask import abort, flash, g, redirect, render_template, request, session
from core import app, db, one, rows, run, limit
from auth import login_as

def google_enabled(): return bool(os.getenv('GOOGLE_CLIENT_ID') and os.getenv('GOOGLE_CLIENT_SECRET'))
def url(): return os.environ.get('PUBLIC_URL','http://127.0.0.1:8040').rstrip('/')
def external(endpoint,data=None,headers=None):
    req=http.Request(endpoint,data=parse.urlencode(data).encode() if data is not None else None,headers=headers or {})
    try:
        with http.urlopen(req,timeout=12) as result: return json.load(result)
    except (OSError,ValueError): abort(502,'The identity provider could not complete the request. Try again.')
@app.context_processor
def integration_flags(): return {'google_enabled':google_enabled()}
@app.get('/auth/google/start')
def start_google():
    if not google_enabled(): abort(404)
    if g.user and g.user['role']=='admin': abort(403)
    state=secrets.token_urlsafe(32)
    verifier=secrets.token_urlsafe(64)
    session['google_flow']=[state,verifier,int(time.time())]
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    return redirect('https://accounts.google.com/o/oauth2/v2/auth?'+parse.urlencode({'client_id':os.environ['GOOGLE_CLIENT_ID'],'redirect_uri':url()+'/auth/google/callback','response_type':'code','scope':'openid email profile','state':state,'code_challenge':challenge,'code_challenge_method':'S256'}))
@app.get('/auth/google/callback')
def google_callback():
    if not google_enabled(): abort(404)
    flow=session.pop('google_flow',None)
    if not flow or not hmac.compare_digest(request.args.get('state',''),flow[0]) or time.time()-flow[2]>600: abort(403,'Restart Google sign-in.')
    token=external('https://oauth2.googleapis.com/token',{'client_id':os.environ['GOOGLE_CLIENT_ID'],'client_secret':os.environ['GOOGLE_CLIENT_SECRET'],'redirect_uri':url()+'/auth/google/callback','grant_type':'authorization_code','code':request.args.get('code',''),'code_verifier':flow[1]})
    if not token.get('access_token'): abort(403)
    profile=external('https://openidconnect.googleapis.com/v1/userinfo',headers={'Authorization':'Bearer '+token['access_token']})
    sub=profile.get('sub')
    email=profile.get('email','').lower()
    if not sub or not email or profile.get('email_verified') is not True: abort(403,'A verified Google email is required.')
    u=one('SELECT u.* FROM users u JOIN google_accounts a ON a.user=u.id WHERE a.subject=?',(sub,))
    if not u:
        if not g.user or g.user['email'].lower()!=email:
            flash('Create or sign in to your Folio account, then link Google from My profile.')
            return redirect('/login')
        u=g.user
        if u['role']!='student': abort(403)
        run('INSERT INTO google_accounts VALUES(?,?)',(sub,u['id']))
    if u['status']!='active' or u['role']!='student' or not u['verified']: abort(403)
    db().commit()
    login_as(u)
    return redirect('/account')
def phone_for(email):
    if not os.getenv('TWILIO_VERIFY_SERVICE') or not os.getenv('TWILIO_ACCOUNT_SID') or not os.getenv('TWILIO_AUTH_TOKEN'): return None
    return json.loads(os.getenv('ADMIN_PHONE_MAP','{}')).get(email.lower())
def twilio(phone,code=None):
    endpoint='https://verify.twilio.com/v2/Services/'+parse.quote(os.environ['TWILIO_VERIFY_SERVICE'],safe='')+('/VerificationCheck' if code else '/Verifications')
    auth=base64.b64encode((os.environ['TWILIO_ACCOUNT_SID']+':'+os.environ['TWILIO_AUTH_TOKEN']).encode()).decode()
    return external(endpoint,{'To':phone,**({'Code':code} if code else {'Channel':'sms'})},{'Authorization':'Basic '+auth})
@app.route('/auth/phone',methods=['GET','POST'])
def verify_phone():
    challenge=session.get('sms_challenge',[])
    if not challenge or time.time()-challenge[1]>600: abort(403,'Restart administrator sign-in.')
    u=one("SELECT * FROM users WHERE id=? AND epoch=? AND role='admin' AND verified AND status='active'",(challenge[0],challenge[2]))
    if not u or not phone_for(u['email']): abort(403)
    if request.method=='GET': return render_template('phone.html')
    limit('sms-code',8,600)
    code=request.form.get('code','')
    if not code.isdigit() or len(code)>10 or twilio(phone_for(u['email']),code).get('status')!='approved': abort(403,'The verification code is invalid.')
    login_as(u)
    return redirect('/admin')
def send_announcements():
    """Run from one scheduled process. Temporary errors are retried next time."""
    if not os.getenv('SMTP_HOST'): raise RuntimeError('Set SMTP_HOST before sending announcements.')
    with app.app_context():
        run("""INSERT OR IGNORE INTO deliveries(announcement,user)
        SELECT a.id,u.id FROM announcements a JOIN users u ON u.notify=1 AND u.verified=1 AND u.status='active'
        WHERE a.start<=CURRENT_TIMESTAMP AND (a.expires IS NULL OR a.expires>CURRENT_TIMESTAMP) AND u.created<=a.start""")
        db().commit()
        targets=rows("""SELECT d.user,d.announcement,a.title,a.body,u.email FROM deliveries d JOIN announcements a ON a.id=d.announcement JOIN users u ON u.id=d.user WHERE u.notify AND u.status='active' AND (a.expires IS NULL OR a.expires>CURRENT_TIMESTAMP) AND d.state<>'sent' AND d.attempted<? LIMIT 200""",(int(time.time())-900,))
        for item in targets:
            key=(item['announcement'],item['user'])
            if not run("UPDATE deliveries SET state='sending',attempted=? WHERE announcement=? AND user=? AND state<>'sent' AND attempted<?",(int(time.time()),*key,int(time.time())-900)).rowcount: continue
            db().commit()
            msg=EmailMessage()
            msg['From']=os.environ['MAIL_FROM']
            msg['To']=item['email']
            msg['Subject']=item['title'].replace('\n',' ').replace('\r',' ')
            msg.set_content(item['body']+'\n\nManage notification preferences: '+url()+'/account#profile')
            with smtplib.SMTP(os.environ['SMTP_HOST'],int(os.getenv('SMTP_PORT',587)),timeout=12) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if os.getenv('SMTP_USER'): smtp.login(os.environ['SMTP_USER'],os.environ['SMTP_PASSWORD'])
                smtp.send_message(msg)
            run("UPDATE deliveries SET state='sent' WHERE announcement=? AND user=?",key)
            db().commit()

