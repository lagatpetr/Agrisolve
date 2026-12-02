import os, secrets, hashlib, hmac, re, io, zipfile
from datetime import datetime, timezone, timedelta
from flask import Flask, request, session, redirect, render_template, abort, jsonify, send_file
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
app=Flask(__name__)
app.config.update(SECRET_KEY=os.environ['SECRET_KEY'], SQLALCHEMY_DATABASE_URI=os.getenv('DATABASE_URL','sqlite:///local.db').replace('postgres://','postgresql://',1), MAX_CONTENT_LENGTH=2*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', SESSION_COOKIE_SECURE=os.getenv('RENDER')=='true')
db=SQLAlchemy(app)
def now(): return datetime.now(timezone.utc).replace(tzinfo=None)
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
class User(db.Model):
 id=db.Column(db.Integer,primary_key=True); email=db.Column(db.String(180),unique=True,nullable=False); password=db.Column(db.String(255),nullable=False)
class Camera(db.Model):
 id=db.Column(db.String(40),primary_key=True); owner=db.Column(db.Integer,nullable=False); key=db.Column(db.String(64),nullable=False); seen=db.Column(db.DateTime); light=db.Column(db.Boolean,default=False)
class Job(db.Model):
 id=db.Column(db.Integer,primary_key=True); camera=db.Column(db.String(40),nullable=False); action=db.Column(db.String(20),nullable=False); sample=db.Column(db.String(80),default=''); created=db.Column(db.DateTime,default=now); done=db.Column(db.Boolean,default=False); failed=db.Column(db.Boolean,default=False)
class Photo(db.Model):
 id=db.Column(db.Integer,primary_key=True); camera=db.Column(db.String(40),nullable=False); job=db.Column(db.Integer,unique=True); sample=db.Column(db.String(80)); created=db.Column(db.DateTime,default=now); jpeg=db.Column(db.LargeBinary,nullable=False)
with app.app_context(): db.create_all()
def user():
 u=db.session.get(User,session.get('uid')) if session.get('uid') else None
 if not u: abort(401)
 return u
def own(cid):
 c=db.session.get(Camera,cid)
 if not c or c.owner!=user().id: abort(404)
 return c
def device(cid):
 c=db.session.get(Camera,cid)
 if not c or not hmac.compare_digest(c.key,digest(request.headers.get('X-Device-Key',''))): abort(401)
 c.seen=now(); return c
def csrf():
 if not hmac.compare_digest(session.get('csrf','missing'),request.form.get('csrf','')): abort(403)
@app.get('/health')
def health(): return 'ok'
@app.route('/login',methods=['GET','POST'])
def login():
 session.setdefault('csrf',secrets.token_hex(24)); error=''
 if request.method=='POST':
  csrf(); email=request.form.get('email','').strip().lower(); pw=request.form.get('password',''); u=User.query.filter_by(email=email).first()
  if request.form.get('mode')=='register':
   if u or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email) or len(email)>180 or not 8<=len(pw)<=128: error='Use a new email and password of 8–128 characters.'
   else:
    u=User(email=email,password=generate_password_hash(pw)); db.session.add(u); db.session.commit(); session.clear(); session['uid']=u.id; return redirect('/')
  elif u and check_password_hash(u.password,pw): session.clear(); session['uid']=u.id; return redirect('/')
  else: error='Invalid credentials.'
 return render_template('login.html',error=error)
@app.post('/logout')
def logout(): csrf(); session.clear(); return redirect('/login')
@app.get('/')
def home():
 if not session.get('uid'): return redirect('/login')
 u=user(); session.setdefault('csrf',secrets.token_hex(24)); cams=Camera.query.filter_by(owner=u.id).all(); cid=request.args.get('camera'); c=own(cid) if cid else (cams[0] if cams else None)
 photos=Photo.query.filter_by(camera=c.id).order_by(Photo.id.desc()).limit(60).all() if c else []; jobs=Job.query.filter_by(camera=c.id).order_by(Job.id.desc()).limit(8).all() if c else []
 return render_template('home.html',cams=cams,c=c,photos=photos,jobs=jobs,online=bool(c and c.seen and now()-c.seen<timedelta(seconds=45)),key=session.pop('newkey',None))
@app.post('/camera')
def create():
 csrf(); u=user(); cid=request.form.get('id','').strip().upper()
 if not re.fullmatch(r'[A-Z0-9-]{3,40}',cid) or db.session.get(Camera,cid): abort(400,'Invalid or already registered ID')
 key=secrets.token_hex(24); db.session.add(Camera(id=cid,owner=u.id,key=digest(key))); db.session.commit(); session['newkey']=key; return redirect('/?camera='+cid)
@app.post('/camera/<cid>/key')
def rotate(cid):
 csrf(); c=own(cid); key=secrets.token_hex(24); c.key=digest(key); db.session.commit(); session['newkey']=key; return redirect('/?camera='+cid)
@app.post('/camera/<cid>/command')
def command(cid):
 csrf(); c=own(cid); action=request.form.get('action'); sample=request.form.get('sample','').strip()[:80]
 if action not in ('light_on','light_off','capture'): abort(400)
 if action=='capture' and not sample: abort(400,'Sample ID required')
 db.session.add(Job(camera=c.id,action=action,sample=sample)); db.session.commit(); return redirect('/?camera='+cid)
@app.get('/api/device/<cid>/next')
def poll(cid):
 c=device(cid); cutoff=now()-timedelta(minutes=3); Job.query.filter(Job.camera==cid,Job.done==False,Job.created<cutoff).update({'done':True,'failed':True}); j=Job.query.filter_by(camera=cid,done=False).order_by(Job.id).first(); db.session.commit(); return jsonify(id=j.id,action=j.action) if j else jsonify(id=0,action='idle')
@app.post('/api/device/<cid>/ack/<int:jid>')
def ack(cid,jid):
 c=device(cid); j=db.session.get(Job,jid)
 if not j or j.camera!=cid or j.action=='capture': abort(404)
 if not j.done: c.light=j.action=='light_on'; j.done=True
 db.session.commit(); return jsonify(ok=True)
@app.post('/api/device/<cid>/photo/<int:jid>')
def upload(cid,jid):
 c=device(cid); j=db.session.get(Job,jid)
 if not j or j.camera!=cid or j.action!='capture': abort(404)
 if j.done: return jsonify(ok=not j.failed), (409 if j.failed else 200)
 data=request.get_data()
 if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'): abort(400,'Expected JPEG')
 db.session.add(Photo(camera=cid,job=jid,sample=j.sample,jpeg=data)); j.done=True; db.session.commit(); return jsonify(ok=True)
@app.get('/photo/<int:pid>')
def photo(pid):
 p=db.session.get(Photo,pid)
 if not p: abort(404)
 own(p.camera); return send_file(io.BytesIO(p.jpeg),mimetype='image/jpeg',download_name=f'{p.camera}_{p.id}.jpg',as_attachment=request.args.get('download')=='1',max_age=0)
@app.get('/camera/<cid>/export')
def export(cid):
 own(cid); out=io.BytesIO()
 with zipfile.ZipFile(out,'w') as z:
  import csv
  manifest=io.StringIO(); writer=csv.writer(manifest); writer.writerow(['filename','sample','captured_utc'])
  for p in Photo.query.filter_by(camera=cid).yield_per(10):
   name=f'{cid}_{p.id}.jpg'; z.writestr(name,p.jpeg); writer.writerow([name,p.sample,p.created.isoformat()+'Z'])
  z.writestr('manifest.csv',manifest.getvalue())
 out.seek(0); return send_file(out,as_attachment=True,download_name=f'{cid}_dataset.zip',mimetype='application/zip')
if __name__=='__main__': app.run(port=int(os.getenv('PORT','8000')))
