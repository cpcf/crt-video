"""576i renderer for an RGB SCART DPI adapter (Raspberry Pi, VC4 KMS).

  mirror-576i.py CRTC_ID CONNECTOR_ID USER LIBEXEC_DIR

Switches the DPI output from its progressive boot mode to 720x576 interlaced,
proves 60 vblank-synchronised page flips with a synthetic pattern, then shows
(highest priority first) film frames, AirPlay and the photo slideshow. The
original mode is restored on exit. Needs a VC4 module that accepts interlaced
DPI modes (see display/vc4-interlace/README.md).

Environment (all optional):
  CRT_AIRPLAY=0          run without UxPlay (idle sources and films only)
  CRT_AIRPLAY_NAME       AirPlay receiver name (default "CRT")
  CRT_UXPLAY             UxPlay binary (default /usr/local/bin/uxplay)
  CRT_SLIDES             slideshow folder (default /var/lib/crt-576i/slides)
"""
import select, struct
import ctypes as C, mmap, os, signal, time, sys, subprocess, pwd, re, pathlib
U=C.c_uint32; S=C.c_uint16; L=C.c_uint64; I=C.c_int; P=C.POINTER; ref=C.byref
class Mode(C.Structure):
 _fields_=[('clock',U)]+[(x,S) for x in 'hdisplay hsync_start hsync_end htotal hskew vdisplay vsync_start vsync_end vtotal vscan'.split()]+[('refresh',U),('flags',U),('type',U),('name',C.c_char*32)]
class Crtc(C.Structure):
 _fields_=[(x,U) for x in 'id fb x y width height'.split()]+[('valid',I),('mode',Mode),('gamma',I)]
d=C.CDLL('libdrm.so.2',use_errno=True)
def bind(n,t,*a):
 f=getattr(d,n); f.restype=t; f.argtypes=a; return f
op=bind('drmOpen',I,C.c_char_p,C.c_char_p)
master=bind('drmSetMaster',I,I)
get=bind('drmModeGetCrtc',P(Crtc),I,U)
free=bind('drmModeFreeCrtc',None,P(Crtc))
setmode=bind('drmModeSetCrtc',I,I,U,U,U,U,P(U),I,P(Mode))
create=bind('drmModeCreateDumbBuffer',I,I,U,U,U,U,P(U),P(U),P(L))
mapbuf=bind('drmModeMapDumbBuffer',I,I,U,P(L))
add=bind('drmModeAddFB',I,I,U,U,C.c_uint8,C.c_uint8,U,U,P(U))
def ck(r,what):
 if r: raise OSError(C.get_errno() if r==-1 else abs(r),what)
fd=op(b'vc4',None)
if fd<0: raise RuntimeError('No VC4 device')
crtc=int(sys.argv[1]); conn=(U*1)(int(sys.argv[2]))
ptr=get(fd,crtc)
if not ptr: raise RuntimeError('No CRTC')
save=Crtc.from_buffer_copy(ptr.contents); free(ptr)
a=save.mode
assert save.valid and a.flags==10 and (a.hdisplay,a.vdisplay) in [(1350,288),(900,288),(900,240)]
b=Mode(13500,720,732,795,864,0,576,580,586,625,0,50,26,0,b'720x576i-test')
ck(master(fd),'DRM master')
root=pathlib.Path(sys.argv[4])
AIRPLAY=os.environ.get('CRT_AIRPLAY','1')!='0'
NAME=os.environ.get('CRT_AIRPLAY_NAME','CRT')
UXPLAY=os.environ.get('CRT_UXPLAY','/usr/local/bin/uxplay')
SLIDES=pathlib.Path(os.environ.get('CRT_SLIDES','/var/lib/crt-576i/slides'))
flip=bind('drmModePageFlip',I,I,U,U,U,C.c_void_p)
def alloc():
 h,p,s,off,fb=U(),U(),L(),L(),U()
 ck(create(fd,720,576,32,0,ref(h),ref(p),ref(s)),'allocate')
 ck(mapbuf(fd,h,ref(off)),'map')
 mm=mmap.mmap(fd,s.value,mmap.MAP_SHARED,mmap.PROT_WRITE,offset=off.value)
 mm[:]=bytes(s.value)
 ck(add(fd,720,576,24,32,p.value,h.value,ref(fb)),'register FB')
 return fb.value,p.value,mm,C.addressof(C.c_ubyte.from_buffer(mm))
buffers=(alloc(),alloc()); front=0; serial=0
poll=select.poll(); poll.register(fd,select.POLLIN)
def swap(back):
 """Flip at the next vblank and wait for it; returns (vblank sequence, timestamp in s)."""
 global front, serial
 serial+=1
 ck(flip(fd,crtc,buffers[back][0],1,serial),'vblank page flip')
 deadline=time.monotonic()+0.4
 while time.monotonic()<deadline:
  events=poll.poll(max(1,int((deadline-time.monotonic())*1000)))
  if not events: continue
  if not events[0][1]&select.POLLIN: raise RuntimeError('DRM event fd failed')
  data=os.read(fd,4096); off=0
  while off+8<=len(data):
   kind,length=struct.unpack_from('=II',data,off)
   if length<8 or off+length>len(data): raise RuntimeError('Malformed DRM event')
   if kind==2 and length>=32 and struct.unpack_from('=Q',data,off+8)[0]==serial:
    front=back
    sec,usec,seq=struct.unpack_from('=III',data,off+16)
    return seq,sec+usec/1e6
   off+=length
 raise RuntimeError('Timed out waiting for flip completion')
class Res(C.Structure):
 _fields_=[('count_fbs',I),('fbs',P(U)),('count_crtcs',I),('crtcs',P(U)),('count_connectors',I),('connectors',P(U)),('count_encoders',I),('encoders',P(U))]+[(x,U) for x in 'min_width max_width min_height max_height'.split()]
class VblReq(C.Structure): _fields_=[('type',U),('sequence',U),('signal',C.c_ulong)]
class VblRep(C.Structure): _fields_=[('type',U),('sequence',U),('tval_sec',C.c_long),('tval_usec',C.c_long)]
class Vbl(C.Union): _fields_=[('request',VblReq),('reply',VblRep)]
resources=bind('drmModeGetResources',P(Res),I); freeres=bind('drmModeFreeResources',None,P(Res))
waitvbl=bind('drmWaitVBlank',I,I,P(Vbl))
rp=resources(fd)
if not rp: raise RuntimeError('No DRM resources')
pipe_index=[rp.contents.crtcs[i] for i in range(rp.contents.count_crtcs)].index(crtc); freeres(rp)
def wait_after(seq):
 """Block until the vblank after sequence seq; returns at once if it has passed."""
 for _ in range(3):
  v=Vbl(); v.request.type=(pipe_index<<1)&0x3e; v.request.sequence=(seq+1)&0xffffffff
  if not waitvbl(fd,ref(v)): return
  if C.get_errno()!=4: break  # retry only EINTR
 print(f'CRT Cinema: vblank wait failed (errno {C.get_errno()})',flush=True)
filter_rows=C.CDLL(str(root/'filter.so')).filter_rows
filter_rows.argtypes=[C.c_void_p,C.c_void_p,U,U,U]; filter_rows.restype=None
size=720*576*4; pixeldata=bytearray(size)
source=(C.c_ubyte*size).from_buffer(pixeldata)
def set_mode(frame,mode,x=0,y=0): ck(setmode(fd,crtc,frame,x,y,conn,1,ref(mode)),'set '+mode.name.decode())
def end(*_): raise KeyboardInterrupt
signal.signal(signal.SIGTERM,end)
pw=pwd.getpwnam(sys.argv[3]); env=dict(os.environ,HOME=pw.pw_dir,USER=pw.pw_name,LOGNAME=pw.pw_name)
pipe='queue max-size-buffers=2 max-size-time=0 max-size-bytes=0 leaky=downstream ! videoconvertscale add-borders=false ! video/x-raw,format=I420,width=640,height=544,pixel-aspect-ratio=1/1 ! videobox left=-38 right=-42 top=-14 bottom=-18 ! videoconvert ! video/x-raw,format=BGRx,width=720,height=576,pixel-aspect-ratio=1/1'
def present():
 target=1-front
 _,stride,_,output=buffers[target]
 filter_rows(source,output,stride,720,576)
 return swap(target)

def synthetic_cmd(w, frames):
 # The preflight counts flips, so every test frame must reach the renderer.
 # Let the pipe apply backpressure; DRM, not the GStreamer clock, paces flips.
 return ['gst-launch-1.0','-q','videotestsrc',f'num-buffers={frames}','!',
         'video/x-raw,format=I420,width=800,height=600,framerate=50/1','!'] + \
        pipe.replace('leaky=downstream','leaky=no').split() + ['!','fdsink',f'fd={w}','sync=false']

def run(make_cmd,limit,label):
 deadline=time.monotonic()+10 if limit else None
 r,w=os.pipe(); q=None; idle=None; film=None; film_shown=False
 try:
  try: q=subprocess.Popen(make_cmd(w),pass_fds=(w,),user=pw.pw_uid,group=pw.pw_gid,extra_groups=os.getgrouplist(pw.pw_name,pw.pw_gid),env=env)
  finally: os.close(w)
  total=0; prev=None; offset=0; last_live=float('-inf')
  check_at=0; peer=None; peer_check=None
  if label in ('AirPlay','Idle'):
   print(f'Receiver started: {NAME}' if label=='AirPlay' else 'Started without AirPlay',flush=True)
   try:
    from idle_slideshow import Slideshow, has_peer
    idle=Slideshow(SLIDES,root/'blend.so')
    peer_check=has_peer
   except Exception as exc:
    print(f'Slide Projector unavailable: {exc}',flush=True)
   try:
    from film_source import FilmSource
    film=FilmSource()
    print('CRT Cinema input ready',flush=True)
   except Exception as exc:
    print(f'CRT Cinema input unavailable: {exc}',flush=True)
  while not limit or total<limit:
   if deadline is not None and time.monotonic() >= deadline:
    raise RuntimeError(f'{label} timed out after {total}/{limit} frames')
   fading=idle is not None and idle.is_fading(time.monotonic())
   watch=[r]+(film.fds() if film is not None else [])
   ready=select.select(watch,[],[],0.015 if fading else 0.15)[0]
   if film is not None:
    # Film playback outranks AirPlay and the slideshow while a session is open.
    if any(x is not r for x in ready) and film.handle(ready):
     film_shown=False
     if idle is not None: idle.pause()
     last_live=float('-inf')
     print('CRT Cinema ended; returning to AirPlay/idle',flush=True)
    if film.ready:
     if not film_shown:
      if idle is not None: idle.pause()
      print('CRT Cinema frames on screen',flush=True); film_shown=True
     film.take(pixeldata); film.pace(wait_after); film.flipped(*present())
     continue
   if r in ready:
    part=os.read(r,size-offset)
    if not part: raise RuntimeError(f'{label} ended after {total} frames; status={q.poll()}')
    pixeldata[offset:offset+len(part)]=part; offset+=len(part)
    if offset<size: continue
    offset=0
    if film is not None and film.active: continue  # keep UxPlay flowing, but the film has the screen
    if idle is not None: idle.pause()
    last_live=time.monotonic(); present(); total+=1
    if total==1 or (limit and total==limit) or total%150==0:
     now=time.monotonic(); rate=f', {(total-prev[0])/(now-prev[1]):.1f} frames/s' if prev else ''
     print(f'{label}: {total} filtered frames sent to local scanout{rate}',flush=True); prev=(total,now)
   elif film is not None and film.active:
    continue  # paused or between frames: keep the film frame on screen
   elif idle is not None and peer_check is not None and offset==0:
    now=time.monotonic()
    if now-last_live<8: continue
    if now>=check_at:
     connected=peer_check(q.pid); check_at=now+1
     if connected and not peer:
      idle.pause(); print('Slide Projector paused for AirPlay connection',flush=True)
     peer=connected
    if not peer:
     try: changed=idle.tick(now,pixeldata,source)
     except Exception as exc:
      print(f'Slide Projector disabled: {exc}',flush=True); idle.close(); idle=None
     else:
      if changed: present()
 finally:
  os.close(r)
  if idle is not None: idle.close()
  if film is not None: film.close()
  if q and q.poll() is None:
   q.send_signal(signal.SIGINT)
   try: q.wait(timeout=4)
   except subprocess.TimeoutExpired: q.kill(); q.wait()
try:
 set_mode(buffers[0][0],b)
 state=pathlib.Path('/sys/kernel/debug/dri/gpu/state').read_text()
 assert 'mode: "720x576i-test"' in state and f'fb={buffers[0][0]}\n' in state
 run(lambda w:synthetic_cmd(w,60),60,'Synthetic')
 assert serial==60
 ptr=get(fd,crtc)
 if not ptr: raise RuntimeError('Could not read CRTC after preflight')
 current=ptr.contents.fb; free(ptr)
 assert current==buffers[front][0], (current,buffers[front][0])
 print(f'Preflight passed: {serial} confirmed vblank flips; framebuffer {current} active',flush=True)
 if not AIRPLAY:
  # A producer that never writes: the loop shows films and the slideshow only.
  run(lambda w:['sleep','infinity'],0,'Idle')
 else:
  run(lambda w:['/usr/bin/stdbuf','-oL','-eL',UXPLAY,'-n',NAME,'-nh','-fs','-s','800x600@50','-fps','50','-avdec','-bt709','-srgb','no','-as','alsasink','-reset','15','-vc',pipe,'-vs',f'fdsink fd={w}'],0,'AirPlay')
except KeyboardInterrupt: pass
finally:
 signal.signal(signal.SIGTERM,signal.SIG_IGN)
 set_mode(save.fb,a,save.x,save.y)
 print('Original mode restored',flush=True)
 for _,_,mm,_ in buffers: mm.close()
 os.close(fd)
