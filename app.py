import argparse, getpass, json, os, shutil, sqlite3
from contextlib import closing
from pathlib import Path
from flask import render_template
from werkzeug.security import generate_password_hash
from werkzeug.exceptions import HTTPException
from core import *
import auth, library, manage, integrations
from library import savepdf

@app.errorhandler(HTTPException)
def http_error(e):
    db().rollback()
    if request.path.startswith(('/admin/upload','/admin/edit')) and request.method=='POST' and e.code in (400,409,413):
        run("INSERT INTO events(kind) VALUES('upload_error')")
        db().commit()
    return render_template('error.html',code=e.code,heading=e.name,message=e.description),e.code
@app.errorhandler(sqlite3.IntegrityError)
def conflict(e):
    db().rollback()
    return render_template('error.html',code=409,heading='Change could not be saved',message='A duplicate or linked record prevents this change.'),409
@app.errorhandler(500)
def failed(e):
    return render_template('error.html',code=500,heading='Library temporarily unavailable',message='Try again shortly. Contact the administrator if the problem continues.'),500
def seed():
    with app.app_context():
        if one("SELECT value FROM settings WHERE name='seeded'"): return
        symbols=['∑','λ','⌘','✿','⚗','↗']
        for index,data in enumerate(json.loads((ROOT/'seed/catalog.json').read_text(encoding='utf-8-sig'))):
            run('INSERT OR IGNORE INTO groups(name,kind,position,icon) VALUES(?,?,?,?)',(data['subject'],'subject',index,symbols[index%6]))
            subject=one("SELECT id FROM groups WHERE name=? AND kind='subject'",(data['subject'],))[0]
            run("INSERT OR IGNORE INTO groups(name,kind) VALUES(?,'category')",(data['type'],))
            category=one("SELECT id FROM groups WHERE name=? AND kind='category'",(data['type'],))[0]
            with (ROOT/'seed'/data['filename']).open('rb') as stream: digest=savepdf(stream,30)
            run("INSERT INTO resources(title,description,subject,category,type,semester,chapter,file,cover,status,featured,author) VALUES(?,?,?,?,?,?,?,?,?,'published',?,'Folio editorial library')",(data['title'],data['description'],subject,category,data['type'],data['semester'],data['chapter'],digest,'seed:'+data['cover'],int(index<3)))
        run("INSERT INTO settings VALUES('seeded','1')")
        db().commit()
def create_admin():
    email=input('Administrator email: ').strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email): raise SystemExit('Enter a valid email.')
    while True:
        pw=getpass.getpass('Administrator password (typing is hidden): ')
        if not 12<=len(pw)<=256:
            print('Use between 12 and 256 characters. Please try again.')
            continue
        if pw==getpass.getpass('Confirm password (typing is hidden): '):
            break
        print('The two entries differed. Please enter your password again.')
    with app.app_context():
        if one('SELECT 1 FROM users WHERE email=?',(email,)): raise SystemExit('This email already has an account.')
        run("INSERT INTO users(name,email,password,role,verified) VALUES('Administrator',?,?,'admin',1)",(email,generate_password_hash(pw)))
        db().commit()
        print('Administrator account created. You can now sign in at /admin/login.')
def bootstrap_admin(suffix=''):
    """Create the first administrator from private hosting configuration."""
    email=os.getenv('ADMIN_EMAIL'+suffix,'').strip().lower()
    pw=os.getenv('ADMIN_PASSWORD'+suffix,'')
    if not suffix and not email and not pw:
        email=os.getenv('FOLIO_ADMIN_EMAIL','').strip().lower()
        pw=os.getenv('FOLIO_ADMIN_PASSWORD','')
    if not email or not pw:
        return
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or not 12<=len(pw)<=256:
        print('Admin setup skipped: check ADMIN_EMAIL and ADMIN_PASSWORD (12–256 characters).',flush=True)
        return
    with app.app_context():
        # Serialize the first-admin check and insert in SQLite.
        conn=db()
        conn.execute('BEGIN IMMEDIATE')
        try:
            if one("SELECT 1 FROM users WHERE role='admin' AND email=?",(email,)):
                conn.rollback()
                return
            if one('SELECT 1 FROM users WHERE email=?',(email,)):
                conn.rollback()
                print('Admin setup skipped: configured email already belongs to an account. Use an unused email.',flush=True)
                return
            run("INSERT INTO users(name,email,password,role,verified) VALUES('Administrator',?,?,'admin',1)",(email,generate_password_hash(pw)))
            conn.commit()
            print('First administrator created successfully.',flush=True)
        except Exception:
            conn.rollback()
            raise


def backup(dest):
    target=Path(dest).resolve()
    if target==DATA or DATA in target.parents: raise SystemExit('Use a new directory outside live data.')
    target.mkdir(parents=True,exist_ok=False)
    with app.app_context(),closing(sqlite3.connect(target/'library.sqlite')) as copy:
        db().backup(copy)
        (target/'files').mkdir()
        for (key,) in copy.execute('SELECT hash FROM files WHERE pages>0'):
            shutil.copy2(STORE/(key+'.pdf'),target/'files')
            shutil.copy2(STORE/(key+'.webp'),target/'files')
        for (key,) in copy.execute("SELECT DISTINCT cover FROM resources WHERE cover<>'' AND cover NOT LIKE 'seed:%'"):
            shutil.copy2(STORE/(key+'.webp'),target/'files')
        for (path,) in copy.execute("SELECT value FROM settings WHERE name IN ('logo','favicon','banner') AND value LIKE '/branding/%'"):
            shutil.copy2(STORE/(path.split('/')[-1]+'.webp'),target/'files')
        if (DATA/'session.key').exists(): shutil.copy2(DATA/'session.key',target)
    (target/'COMPLETE').touch()
init()
bootstrap_admin()
bootstrap_admin('_2')
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('command',choices=['serve','init','seed','create-admin','backup','notify'])
    parser.add_argument('--destination')
    parser.add_argument('--port',type=int,default=int(os.getenv('PORT','8040')))
    args=parser.parse_args()
    if args.command=='seed': seed()
    elif args.command=='notify': integrations.send_announcements()
    elif args.command=='create-admin': create_admin()
    elif args.command=='backup':
        if not args.destination: parser.error('--destination is required')
        backup(args.destination)
    elif args.command=='serve':
        from waitress import serve
        print(f'Folio listening on port {args.port}',flush=True)
        serve(app,host=os.getenv('BIND','127.0.0.1'),port=args.port,max_request_body_size=260*1024**2)

