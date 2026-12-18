// Local canvas renderer. The only audio input is a normalized level, never samples.
(() => {
  const canvas = document.getElementById("vh-field");
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const tau = Math.PI * 2, {sin, cos, sqrt} = Math;
  const meter = document.querySelector(".vh-meter");
  let width, height, radius, scale, last = 0, frame = 0, energy = 0, peak = 0;
  let seed = 182;
  const random = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  const stars = Array.from({length: 950}, () => [random(), random(), random(), random()]);
  const points = Array.from({length: 6200}, () => {
    const z = random() * 2 - 1, r = sqrt(1-z*z), a = tau * random();
    return [r*cos(a), r*sin(a), z, random()];
  });

  function glow(x,y,r,color) {
    const g = ctx.createRadialGradient(x,y,0,x,y,r);
    g.addColorStop(0,color);
    g.addColorStop(1,"transparent");
    ctx.fillStyle = g;
    ctx.fillRect(x-r,y-r,2*r,2*r);
  }

  function waves(t, amp) {
    const w = width/2, r = radius;
    for (let i=0;i<34;i++) {
      const k = i/33;
      ctx.beginPath();
      for (let x=-w;x<=w+5;x+=5) {
        const u = x/w, v = x/r;
        const y = r*(.08*sin(v*2+t)+(.18+.11*amp)*sin(v*2.6+3.3*k+t*.62)*
          cos(v*.85+k*1.8-t*.33)+.24*cos(v*1.2+t*.4+2*k)+.07*sin(v*4-k*3+t))*(1-.5*u*u);
        ctx.lineTo(x,y);
      }
      ctx.lineWidth = i%10 ? .72 : 1.15;
      ctx.strokeStyle = i%10 ? "rgba(241,166,59,.105)" : "rgba(255,206,114,.35)";
      ctx.stroke();
    }
  }

  function rings(r,t) {
    for (const size of [1.14,1.22]) {
      ctx.beginPath();ctx.arc(0,0,r*size,0,tau);
      ctx.strokeStyle = "#ffdf922b";ctx.lineWidth = .8;ctx.stroke();
    }
    ctx.beginPath();
    for(let i=0;i<180;i++) {
      const a=i*tau/180, len=i%15 ? 2 : 7;
      ctx.moveTo(r*1.18*cos(a),r*1.18*sin(a));
      ctx.lineTo((r*1.18+len)*cos(a),(r*1.18+len)*sin(a));
    }
    ctx.strokeStyle="#ffde9666";ctx.stroke();
    for (const a of [.45,2.77,4.32,5.42]) {
      const theta = a+t*.14;
      ctx.beginPath();ctx.arc(0,0,r*1.22,theta-.32,theta);
      ctx.strokeStyle="#ffe3a4a6";ctx.lineWidth=1.3;ctx.stroke();
      const x = r*1.22*cos(theta), y = r*1.22*sin(theta);
      glow(x,y,12,"#ffad36bb");glow(x,y,3.3,"#fff2b7");
    }
  }

  // Project a twisted, rotating set of latitude curves onto a pulsating shell.
  function shell(t,r,amp) {
    const gradient = ctx.createRadialGradient(0,0,r*.2,0,0,r*1.08);
    gradient.addColorStop(0,"#14100d"); gradient.addColorStop(.68,"#211508");
    gradient.addColorStop(.9,"#56300a"); gradient.addColorStop(1,"#d4892100");
    ctx.globalCompositeOperation="source-over";
    ctx.fillStyle=gradient;
    ctx.beginPath();ctx.arc(0,0,r*1.08,0,tau);ctx.fill();
    ctx.globalCompositeOperation="lighter";
    const tilt = .46+.32*sin(t*.67), ct = cos(tilt), st = sin(tilt);
    const turn = -.5+.37*cos(t*.51);
    ctx.rotate(turn);
    const segments = 180;
    const bands = Math.max(64,Math.min(124,Math.floor(r*.67)));
    for(let i=1;i<bands;i++){
      const lat=Math.PI*(i/bands-.5), y=sin(lat), ring=cos(lat);
      const phase=t+lat*3.1, swirl=.85*sin(phase*.72)+.16*amp;
      const a=ct*cos(swirl)-st*sin(swirl), b=st*cos(swirl)+ct*sin(swirl);
      ctx.beginPath();
      for(let j=0;j<=segments;j++){
        const lon=tau*j/segments;
        const f = sin(3*lon+phase)+.46*sin(5*lon-1.6*t+4*lat);
        const rad=1+(.052+.03*amp)*f*ring+.036*cos(6*lat-t);
        const x=ring*cos(lon), z=ring*sin(lon);
        const h = y+.15*ring*ring*sin(2*lon+t+lat*4);
        const v=h*a-z*b, depth=z*a+h*b;
        const twist=.68*v+.36*sin(depth*3+t*.85), c=cos(twist), s=sin(twist);
        const px=(x*c-v*s)*rad*r, py=(x*s+v*c)*rad*r;
        if(depth<-.08) ctx.moveTo(px,py);
        else ctx.lineTo(px,py);
      }
      const luminance=.26+.27*(.5+.5*sin(lat*8-t))+.24*amp;
      ctx.strokeStyle="rgba(255,177,63,"+luminance+")";
      ctx.lineWidth=.78;ctx.stroke();
    }
    const c=cos(t*.5),s=sin(t*.5);
    for(const [x,y,z,p] of points){
      const v=x*c-z*s,h=x*s+z*c;
      const wave=sin(5*v+3*y+t)*cos(4*h-3*y-t*.65);
      const d=r*(.95+.085*wave+.045*sin(y*8+t)+.05*amp+p*.04);
      const size=.4+p*p*1.2;
      ctx.fillStyle=p>.93?"#fff2b6":"#ffc454";
      ctx.globalAlpha=(.14+.74*p)*(.64+.36*h);
      ctx.fillRect(v*d,y*d,size,size);
    }
    ctx.globalAlpha=1;
    ctx.rotate(-turn);
  }

  function draw(now) {
    const state=document.body.dataset.state;
    const quiet=document.getElementById("voice-home").hasAttribute("data-quiet");
    const reduced=motion.matches;
    peak*=.84;
    energy+=(peak-energy)*.28;
    const amp=quiet||reduced ? 0 : energy;
    const t=reduced?1.8:now*.00055;
    const r=radius*(1+.016*sin(t*3)+.068*amp);
    meter.style.setProperty("--amp",String(.78+amp*.84));
    ctx.setTransform(scale,0,0,scale,0,0);
    ctx.clearRect(0,0,width,height);
    ctx.globalCompositeOperation="lighter";
    for(const [x,y,p,a] of stars) {
      ctx.fillStyle=p>.55?"#ffd388":"#beb8b5";
      ctx.globalAlpha=(.06+.38*a*a)*(.8+.2*sin(t*2+x*47));
      ctx.fillRect(width*x,height*y,.4+p*1.15,.4+p*1.15);
    }
    ctx.globalAlpha=1;
    ctx.translate(width/2,height*.39);
    glow(0,0,r*1.85,"#be680c40");
    waves(t,amp);
    rings(radius,t+(state==="thinking"?t*3:0));
    shell(t,r*.96,amp);
  }

  function loop(now) {
    if(!motion.matches) frame=requestAnimationFrame(loop);
    if(now-last<33 && !motion.matches) return;
    last=now;
    draw(now);
  }
  function resize(){
    cancelAnimationFrame(frame);
    width=canvas.clientWidth;height=canvas.clientHeight;
    if(!width || !height || document.hidden) return;
    radius=document.getElementById("vh-orb").offsetWidth/2;
    scale=Math.min(2,Math.max(1.25,devicePixelRatio),2200/width);
    canvas.width=Math.round(width*scale);canvas.height=Math.round(height*scale);
    loop(performance.now());
  }
  new ResizeObserver(resize).observe(canvas);
  document.addEventListener("visibilitychange",resize);
  motion.addEventListener("change",resize);
  window.voiceLevel = value => { peak=Math.max(peak,Math.min(1,Math.max(0,Number(value)||0)*2.3)); };
})();
