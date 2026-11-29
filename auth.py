import hmac, hashlib, os, secrets, smtplib, ssl, time
from email.message import EmailMessage
from flask import abort, flash, g, redirect, render_template, request, session
from werkzeug.security import generate_password_hash, check_password_hash
from core import *
def password():
    pw=request.form.get('password','')
    if not 12<=len(pw)<=256 or pw!=request.form.get('confirm'): abort(400,'Use 12–256 characters and enter the same password twice.')
    return generate_password_hash(pw)
def mail(user,purpose):
    token=secrets.token_urlsafe(32)
    run('DELETE FROM tokens WHERE user=? AND purpose=?',(user['id'],purpose))
    run('INSERT INTO tokens VALUES(?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),user['id'],purpose,int(time.time())+(600 if purpose=='mfa' else 1800)))
    base=os.environ.get('PUBLIC_URL','http://127.0.0.1:8040').rstrip('/')
    link=base+'/auth/'+purpose+'/'+token
    msg=EmailMessage()
    msg['Subject']={'verify':'Verify your Folio account','reset':'Reset your Folio password','mfa':'Confirm your administrator sign-in'}[purpose]
    msg['From']=os.getenv('MAIL_FROM','folio@localhost')
    msg['To']=user['email']
    msg.set_content(f'{msg["Subject"]}\n\nOpen this link to continue:\n{link}\n\nIgnore this message if you did not request it.')
    deliver(msg,purpose)

def deliver(msg,purpose):
    if os.getenv('MAIL_MODE')=='console' and (purpose!='otp') and not app.config['SESSION_COOKIE_SECURE']:
        outbox=DATA/'local-mail'
        outbox.mkdir(mode=0o700,exist_ok=True)
        with (outbox/(str(time.time_ns())+'-'+purpose+'.eml')).open('x',encoding='utf-8') as copy:
            copy.write(msg.as_string())
        print(msg.as_string(),flush=True)
    else:
        from mail_transport import send
        try:
            send(msg)
        except (OSError,ValueError,KeyError,smtplib.SMTPException): abort(503,'We could not send your email. Please try again after the administrator checks the email settings.')
def login_as(u,remember=False):
    session.clear()
    session.update(uid=u['id'],epoch=u['epoch'],csrf=secrets.token_urlsafe(24))
    session.permanent=remember
def student_session(u,remember=False):
    login_as(u,remember)
    return redirect('/account')

@app.route('/register',methods=['GET','POST'])
def register():
    if g.cfg['registration']!='1': abort(403,'Registration is currently closed.')
    if request.method=='POST':
        limit('register',10,3600)
        name=required('name',120)
        email=required('email',254).lower()
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or not val('terms'): abort(400,'Enter a valid email and accept the terms.')
        raw=request.form.get('password','')
        if not 12<=len(raw)<=256: abort(400,'Choose a password of 12 to 256 characters.')
        created=run('INSERT OR IGNORE INTO users(name,email,password,verified) VALUES(?,?,?,0)',(name,email,generate_password_hash(raw))).rowcount
        db().commit()
        if not created:
            flash('An account already uses this email. Sign in with your password.')
            return redirect('/login')
        return begin_signup(one('SELECT * FROM users WHERE email=?',(email,)))
    return render_template('auth.html',mode='register')
def begin_signup(u):
    session.clear()
    session.update(pending=u['id'],remember=bool(val('remember')))
    return send_code(u)

def otp_hash(challenge,code):
    return hmac.new(app.secret_key.encode(),(challenge+':'+code).encode(),hashlib.sha256).hexdigest()

def send_code(u):
    limit('otp-send-'+str(u['id']),6,900)
    challenge=secrets.token_urlsafe(32)
    code=f'{secrets.randbelow(1000000):06d}'
    run("DELETE FROM tokens WHERE user=? AND purpose='otp'",(u['id'],))
    run('INSERT INTO tokens VALUES(?,?,?,?)',(otp_hash(challenge,code),u['id'],'otp',int(time.time())+600))
    msg=EmailMessage()
    msg['Subject']='Your Folio verification code'
    msg['From']='folio@localhost'
    msg['To']=u['email']
    msg.set_content('Verification code: '+code+'\nEnter this code in Folio within 10 minutes.')
    deliver(msg,'otp')
    db().commit()
    session['otp_challenge']=challenge
    return redirect('/verify-email')

@app.route('/verify-email',methods=['GET','POST'])
def verify_email():
    u=one("SELECT * FROM users WHERE id=? AND verified=0 AND status='active'",(session.get('pending'),))
    if not u: return redirect('/login')
    if request.method=='POST':
        if val('action')=='resend': return send_code(u)
        limit('otp-check-'+str(u['id']),8,600)
        digest=otp_hash(session.get('otp_challenge',''),val('code',8))
        if run("DELETE FROM tokens WHERE hash=? AND user=? AND expires>? AND purpose='otp'",(digest,u['id'],int(time.time()))).rowcount:
            run('UPDATE users SET verified=1 WHERE id=?',(u['id'],))
            db().commit()
            if u['role']=='admin':
                session.clear()
                flash('Email verified. Sign in to your administrator account.')
                return redirect('/admin/login')
            return student_session(u,session.get('remember'))
        flash('Incorrect or expired code. Try again or send a new code.')
    return render_template('code.html',email=u['email'])

@app.route('/login',methods=['GET','POST'])
@app.route('/admin/login',methods=['GET','POST'])
def login():
    staff=request.path.startswith('/admin')
    if request.method=='POST':
        limit('login',20,900)
        u=one('SELECT * FROM users WHERE email=?',(val('email',254),))
        if not u or not check_password_hash(u['password'],request.form.get('password','')[:257]) or u['status']!='active' or (u['role']=='admin')!=staff: abort(401,'Check your credentials, verification and sign-in portal.')
        if staff:
            if not u['verified']: return begin_signup(u)
            from integrations import phone_for, twilio
            phone=phone_for(u['email'])
            if phone:
                twilio(phone)
                session['sms_challenge']=[u['id'],int(time.time()),u['epoch']]
                return redirect('/auth/phone')
            if os.getenv('LOCAL_ADMIN_PASSWORD_LOGIN')=='1' and os.getenv('MAIL_MODE')=='console' and request.remote_addr in ('127.0.0.1','::1'):
                login_as(u)
                return redirect('/')
            session['challenge']=u['id']
            mail(u,'mfa')
            db().commit()
            flash('Local preview: open the latest mfa.eml message in the private local-mail folder and open its link to finish signing in.' if os.getenv('MAIL_MODE')=='console' else 'Open the link in your administrator verification email.')
            return redirect('/admin/login')
        if not u['verified']: return begin_signup(u)
        return student_session(u,bool(val('remember')))
    return render_template('auth.html',mode='admin' if staff else 'login')
def reset_code(u,challenge):
    code=f'{secrets.randbelow(1000000):06d}'
    run("DELETE FROM tokens WHERE user=? AND purpose='reset-otp'",(u['id'],))
    run('INSERT INTO tokens VALUES(?,?,?,?)',(otp_hash(challenge,code),u['id'],'reset-otp',int(time.time())+600))
    msg=EmailMessage()
    msg['Subject']='Confirm your Folio password reset'
    msg['From']='folio@localhost'
    msg['To']=u['email']
    msg.set_content('Password reset code: '+code+'\nEnter it in Folio within 10 minutes to confirm your new password. Ignore this email if you did not request a reset.')
    deliver(msg,'otp')

@app.route('/forgot',methods=['GET','POST'])
def forgot():
    if request.method=='GET': return render_template('forgot.html')
    limit('forgot',8,900)
    raw=request.form.get('password','')
    if not 12<=len(raw)<=256: abort(400,'Choose a password between 12 and 256 characters.')
    email=required('email',254).lower()
    u=one("SELECT * FROM users WHERE email=? AND status='active'",(email,))
    challenge=secrets.token_urlsafe(32)
    now=int(time.time())
    run('DELETE FROM reset_requests WHERE expires<=?',(now,))
    if u:
        run('DELETE FROM reset_requests WHERE user=?',(u['id'],))
        run('INSERT INTO reset_requests VALUES(?,?,?,?,?)',(challenge,u['id'],generate_password_hash(raw),u['epoch'],now+600))
        reset_code(u,challenge)
    db().commit()
    session['reset_flow']=[challenge,email]
    return redirect('/forgot/verify')

@app.route('/forgot/verify',methods=['GET','POST'])
def verify_password_reset():
    flow=session.get('reset_flow')
    if not flow: return redirect('/forgot')
    challenge,email=flow
    if request.method=='POST':
        limit('reset-check-'+email,8,600)
        db().execute('BEGIN IMMEDIATE')
        u=one("SELECT u.*,r.password proposed FROM reset_requests r JOIN users u ON u.id=r.user WHERE r.id=? AND r.expires>? AND r.epoch=u.epoch AND u.status='active'",(challenge,int(time.time())))
        if val('action')=='resend':
            if u:
                reset_code(u,challenge)
                run('UPDATE reset_requests SET expires=? WHERE id=?',(int(time.time())+600,challenge))
            db().commit()
            flash('If your request is active, a new code has been sent.')
            return redirect('/forgot/verify')
        digest=otp_hash(challenge,val('code',8))
        if u and run("DELETE FROM tokens WHERE hash=? AND user=? AND purpose='reset-otp' AND expires>?",(digest,u['id'],int(time.time()))).rowcount:
            run('UPDATE users SET password=?,epoch=epoch+1 WHERE id=?',(u['proposed'],u['id']))
            run('DELETE FROM tokens WHERE user=?',(u['id'],))
            run('DELETE FROM reset_requests WHERE user=?',(u['id'],))
            db().commit()
            session.clear()
            flash('Password updated. Sign in with your new password.')
            return redirect('/admin/login' if u['role']=='admin' else '/login')
        db().rollback()
        flash('Incorrect or expired code. Try again, or start a new reset.')
    return render_template('code.html',email=email,reset=True)

@app.route('/auth/<purpose>/<token>',methods=['GET','POST'])
def redeem(purpose,token):
    hashed=hashlib.sha256(token.encode()).hexdigest()
    u=one("SELECT u.* FROM users u JOIN tokens t ON t.user=u.id WHERE hash=? AND purpose=? AND expires>? AND status='active'",(hashed,purpose,int(time.time())))
    if not u or purpose not in ('verify','reset','mfa'): abort(410,'This link has expired or has already been used.')
    if purpose=='mfa' and u['role']!='admin': abort(403)
    if purpose=='mfa' and session.get('challenge')!=u['id']:
        if request.method=='GET': return render_template('confirm_admin.html')
        limit('admin-confirm',12,900)
        if not check_password_hash(u['password'],request.form.get('password','')[:257]):
            return render_template('confirm_admin.html',error='Enter your administrator password to continue.'),403
    if request.method=='GET': return render_template('auth.html',mode=purpose)
    if purpose=='verify':
        limit('verify',12,900)
        if not check_password_hash(u['password'],request.form.get('password','')[:257]): abort(403,'Enter the password you chose at registration.')
    if run('DELETE FROM tokens WHERE hash=?',(hashed,)).rowcount!=1: abort(410)
    if purpose=='reset':
        run('UPDATE users SET password=?,epoch=epoch+1 WHERE id=?',(password(),u['id']))
        run('DELETE FROM tokens WHERE user=?',(u['id'],))
    if purpose=='verify': run('UPDATE users SET verified=1 WHERE id=?',(u['id'],))
    if purpose=='mfa': login_as(u)
    db().commit()
    if purpose=='mfa': return redirect('/admin')
    flash('Your account is ready to sign in.')
    return redirect('/admin/login' if u['role']=='admin' else '/login')
@app.post('/logout')
def logout():
    if g.user:
        run('UPDATE users SET epoch=epoch+1 WHERE id=?',(g.user['id'],))
        db().commit()
    session.clear()
    return redirect('/')

