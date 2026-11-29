import hashlib, os, re, secrets, sqlite3, time
from pathlib import Path
from functools import wraps
from flask import Flask, abort, flash, g, redirect, request, session, url_for
from werkzeug.exceptions import HTTPException

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get('FOLIO_DATA', ROOT / 'instance')).resolve()
DATA.mkdir(parents=True, exist_ok=True)
STORE = DATA / 'files'
STORE.mkdir(exist_ok=True)
secret = os.getenv('SECRET_KEY')
if not secret:
    path = DATA / 'session.key'
    try:
        with path.open('x') as f: f.write(secrets.token_hex(48))
    except FileExistsError: pass
    secret = path.read_text().strip()
app = Flask(__name__)
app.config.update(SECRET_KEY=secret,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',SESSION_COOKIE_SECURE=os.getenv('HTTPS')=='1',MAX_CONTENT_LENGTH=260*1024**2)
def db():
    if 'db' not in g:
        g.db=sqlite3.connect(DATA/'library.sqlite',timeout=15)
        g.db.row_factory=sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db
@app.teardown_appcontext
def close(error):
    if 'db' in g: g.db.close()
def rows(sql,args=()): return db().execute(sql,args).fetchall()
def one(sql,args=()): return db().execute(sql,args).fetchone()
def run(sql,args=()): return db().execute(sql,args)
def log(action): run('INSERT INTO audit(user,action) VALUES(?,?)',(g.user['id'] if g.user else None,action))
DEFAULT={'name':'Folio','welcome':'Find your next study resource.','description':'Laptop repair walkthroughs, board references and workshop downloads.','contact':'','footer':'Laptop repair guides and workshop files.','primary':'#5446bd','secondary':'#17263d','logo':'','favicon':'','banner':'','social':'','privacy':'Folio stores your account, bookmarks and reading history to provide the library. Contact the library administrator about your data.','terms':'Use materials for study and respect the rights of authors. Report copyright or accuracy concerns through the contact form.','registration':'1','guest_read':'1','guest_download':'1','downloads':'1','guest_feedback':'1','maintenance':'0','max_mb':'30'}
def settings(): return DEFAULT | dict((r['name'],r['value']) for r in rows('SELECT * FROM settings'))
def admin():
    return bool(g.user and g.user['role']=='admin')
def protect(role=None):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args,**kwargs):
            if not g.user:
                if request.method=='GET': return redirect('/admin/login' if role=='admin' else '/login')
                abort(401)
            if role=='admin' and not admin(): abort(403)
            return fn(*args,**kwargs)
        return wrapped
    return decorator
def limit(key,n,seconds):
    now=int(time.time())
    bucket=hashlib.sha256((key+'|'+(request.remote_addr or '')).encode()).hexdigest()
    run('DELETE FROM attempts WHERE bucket=? AND start<=?',(bucket,now-seconds))
    run('INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(bucket) DO UPDATE SET total=total+1',(bucket,now))
    count=one('SELECT total FROM attempts WHERE bucket=?',(bucket,))[0]
    db().commit()
    if count>n: abort(429,'Too many attempts. Please try again later.')
@app.before_request
def prepare():
    if request.endpoint=='static': return
    g.cfg=settings()
    g.user=one("SELECT * FROM users WHERE id=? AND status='active' AND verified=1 AND epoch=?",(session.get('uid'),session.get('epoch')))
    if not g.user and 'uid' in session: session.clear()
    session.setdefault('csrf',secrets.token_urlsafe(24))
    if request.method=='POST' and (request.content_length or 0)>app.config['MAX_CONTENT_LENGTH']: abort(413,'The combined upload exceeds the server limit.')
    if request.method=='POST' and not secrets.compare_digest(session['csrf'],request.headers.get('X-CSRF-Token') or request.form.get('csrf','')): abort(403,'This form expired. Refresh the page and try again.')
    if g.cfg['maintenance']=='1' and not admin() and not request.path.startswith(('/admin','/auth/','/forgot','/reset')): abort(503,'The library is undergoing maintenance.')
@app.after_request
def headers(res):
    res.headers.update({'X-Content-Type-Options':'nosniff','Referrer-Policy':'same-origin','X-Frame-Options':'SAMEORIGIN','Content-Security-Policy':"default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-src 'self' blob: https://www.youtube-nocookie.com; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'","Permissions-Policy":"camera=(), microphone=(), geolocation=()"})
    if request.endpoint!='static': res.headers['Cache-Control']='private, no-store'
    if request.path.startswith(('/admin','/account','/auth','/reset','/file','/reader')): res.headers['X-Robots-Tag']='noindex'
    return res
@app.context_processor
def context(): return {'cfg':getattr(g,'cfg',DEFAULT),'user':getattr(g,'user',None),'is_admin':admin() if hasattr(g,'user') else False}
def val(key,limit=500): return request.form.get(key,'').strip()[:limit]
def required(key,maxlen=500):
    value=val(key,maxlen)
    if not value: abort(400,'Please complete the '+key+' field.')
    return value
def init():
    with app.app_context():
        version=db().execute('PRAGMA user_version').fetchone()[0]
        for migration in sorted((ROOT/'migrations').glob('*.sql')):
            if int(migration.stem)>version:
                db().executescript('BEGIN IMMEDIATE;\n'+migration.read_text()+'\nCOMMIT;')
        db().execute('PRAGMA journal_mode=WAL')
        db().commit()

