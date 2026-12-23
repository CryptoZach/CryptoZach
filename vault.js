
(function(){
  var root = document.documentElement;
  function get(k){ try { return localStorage.getItem(k); } catch(e){ return null; } }
  function set(k,v){ try { localStorage.setItem(k,v); } catch(e){} }

  /* dial collapse on the header brand mark, click-triggered, self-clearing */
  (function(){
    var mark = document.querySelector('.vault-headdial');
    var link = document.querySelector('.brand a');
    if (!mark || !link) return;
    link.addEventListener('click', function(){
      mark.classList.remove('collapse');
      void mark.getBoundingClientRect().width;   /* force a restart */
      mark.classList.add('collapse');
    });
    mark.addEventListener('animationend', function(e){
      if (e.animationName === 'markCollapse') mark.classList.remove('collapse');
    });
  })();

  /* THE TOGGLE IS NOT ALWAYS OURS. Every page that loads script.js already has a
     click handler on #themeToggle, keyed on 'theme', and binding a second one
     here would toggle twice per click, leaving the switch looking dead. That is
     the exact failure 6a7ac2196 fixed on all 50 interior pages. Measured: the
     homepage loads no script.js (its two matches are both in comments), the 50
     interior pages all load it, so the presence of that tag is an exact
     discriminator. Take the toggle only when nothing else holds it. */
  var themeOwner = !document.querySelector('script[src*="script.js"]');
  if (themeOwner){
    var saved = get('vm-theme');
    if (saved) root.setAttribute('data-theme', saved);
    var tgBtn = document.getElementById('themeToggle');
    if (tgBtn) tgBtn.addEventListener('click', function(){
      var dark = getComputedStyle(root).colorScheme.indexOf('dark') > -1;
      var next = dark ? 'light' : 'dark';
      root.setAttribute('data-theme', next); set('vm-theme', next);
    });
  }
  /* The hero field (matrix, reef, pile) lives only in home.js. A second copy stood here until 2026-12-22; no page
     that loads this file has the field's canvases, so it never ran. */
})();


/* Mountable dial. The homepage figure gets the full instrument, with the rim
   grind and its sparks under the pointer. Interior page headers mount the SAME
   dial in COMPACT form: compact attaches no pointer listeners, so `cur` stays
   null and every grind, spark, bolt-ding and core-glow branch below is already
   inert by its own guard. Compact also lowers the 200px floor, which exists so
   the homepage figure never renders below its detail threshold. */
function vaultMountDial(cv, opts){
  if (!cv) return;
  opts = opts || {};
  var compact = !!opts.compact;
  var minSize = opts.minSize || (compact ? 120 : 200);
  var ctx = cv.getContext('2d'), TAU = Math.PI * 2;
  var motionQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
  var reduce = motionQuery.matches;
  var spin = 0, size = 320, root = document.documentElement;
  var SPIN_SCALE = compact ? 5.2 : 1;
  /* Every rate below is per 60 Hz frame. frame() scales them by the real
     interval, the way the hero field does, because requestAnimationFrame runs
     at the display's rate: measured 2.0x at 120 Hz on spin, grind, glow, bolt
     fade, spark life and sparks per second before this (see
     scripts/check_homepage_animation_budgets.cjs). */
  var DIAL_FRAME_MS = 1000 / 60, previousFrame = null, sparkDebt = 0;
  var COARSE_DIAL = !!(window.matchMedia && window.matchMedia('(pointer: coarse)').matches);
  /* draw() read four computed styles off the root every frame, on both dials,
     to fetch three custom properties and the colour scheme. Each read resolves
     the whole root style. Measured at 390x844 dpr3: 5,094 style resolutions in
     three idle seconds, ~1,700 a second for values that change only when the
     theme does. Resolve them on a flag instead, and set the flag from the two
     things that can actually change them. */
  var skinDirty = true, skinA, skinHot, skinInk, skinDark;
  function readSkin(){
    skinDirty = false;
    var cs = getComputedStyle(root);
    skinA    = cs.getPropertyValue('--accent').trim()     || '#5b9cf5';
    skinHot  = cs.getPropertyValue('--accent-hot').trim() || '#7ab0ff';
    skinInk  = cs.getPropertyValue('--ink-mute').trim()   || '#9ca3af';
    skinDark = cs.colorScheme.indexOf('dark') > -1;
  }
  /* The loop can be stopped when the theme flips (off screen, hidden tab,
     reduced motion), and a stopped loop would leave the old palette baked into
     a canvas that is about to come back into view. Mark the skin stale, and
     repaint here if nothing else is going to. */
  function reskin(){ skinDirty = true; if (!raf) draw(); }
  if (window.MutationObserver){
    new MutationObserver(reskin)
      .observe(root, { attributes: true, attributeFilter: ['data-theme'] });
  }
  (function(){
    var mq = window.matchMedia('(prefers-color-scheme: dark)');
    mq.addEventListener ? mq.addEventListener('change', reskin) : mq.addListener(reskin);
  })();
  function rgbaA(c, a){ return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')'; }
  function rgba(hex, a){
    hex = hex.replace('#','');
    if (hex.length === 3) hex = hex[0]+hex[0]+hex[1]+hex[1]+hex[2]+hex[2];
    var n = parseInt(hex, 16);
    return 'rgba('+((n>>16)&255)+','+((n>>8)&255)+','+(n&255)+','+a+')';
  }
  /* ── THE GRIND ──────────────────────────────────────────────────────────────
     Bring the cursor to the rim and it bites: sparks are thrown along the tangent,
     in the direction the ring turns, then fall and burn out. The contact keeps a
     hot glow that outlives it for a moment. All of this lives in the dial's
     translated space, origin at the centre. */
  var sparks = [], cur = null, grind = 0, grindA = 0, curSpeed = 0;
  var SPARK_MAX = 340;
  /* Which way you drag decides what the rim does. The ring turns clockwise, so a
     clockwise drag rides WITH it and glides: a lighter, gold shower. A
     counterclockwise drag cuts AGAINST it, bites, throws red and yellow, and
     drags the wheel down. grindDir is +1 with, -1 against, 0 while still. */
  var grindDir = 0, lastA = null, dirHeld = 0, strike = 0;
  /* true only while the pointer is actually TRAVELLING along the rim */
  var gMoving = false;
  /* one ding per bolt: it lights teal as the contact point passes over it */
  var boltDing = new Array(19).fill(0);
  var captionTarget = null, captionGlow = { ticks: 0, bolts: 0 }, captionTime = 0;
  /* the core lights while the cursor is anywhere on the dial */
  var coreGlow = 0;
  var RED   = [255, 92, 38],  YEL  = [255, 214, 96];   /* hot metal */
  var ROYAL = [58, 96, 232],  TEAL = [42, 214, 196];   /* cold arc  */
  var TEAL_PALE = [168, 245, 236];
  /* Pointer coordinates below are compared against `size`, the LOGICAL dial
     space, not the CSS box, so they only agree when the two are the same
     scale. A compact dial is drawn at minSize and displayed far smaller, so
     attaching these would put the contact test in the wrong coordinate space
     as well as spend a rim-grind budget on a 30px ornament. */
  if (!compact){
    var stage = cv.closest('.dialstage') || cv;
    var rim = stage.querySelector('#dial-gesture-rim');
    var dragId = null, lastTrack = 0;
    var track = function(e){
      if (e.isPrimary === false || (dragId !== null && e.pointerId !== dragId)) return;
      var b = cv.getBoundingClientRect();
      var nx = (e.clientX - b.left) * size / b.width;
      var ny = (e.clientY - b.top) * size / b.height;
      /* px per 60 Hz frame (1000/60 ms), whatever the event rate: a 120 Hz
         pointer reports half the distance per event for the same hand speed,
         and read raw it halved the sparks. The literal keeps this block
         standalone for check_homepage_matrix.cjs, which runs it alone. */
      var now = performance.now();
      if (cur) curSpeed = Math.min(3, Math.hypot(nx - cur.x, ny - cur.y) * (1000 / 60) / Math.max(4, now - lastTrack));
      lastTrack = now;
      cur = { x: nx, y: ny };
    };
    stage.addEventListener('pointermove', track, {passive:true});
    /* A tap gets a short glow. A rim drag retains its pointer even when the
       finger leaves the ring, and touch-action decides ownership before the
       browser can turn a vertical segment into a page scroll. */
    var HOLD_MS = 260, holdUntil = 0, holdTimer = null;
    stage.addEventListener('pointerdown', function(e){
      if (e.isPrimary === false || dragId !== null) return;
      if (holdTimer){ clearTimeout(holdTimer); holdTimer = null; }
      curSpeed = 0; track(e);
      holdUntil = performance.now() + HOLD_MS;
      if (rim && e.target === rim){
        dragId = e.pointerId;
        stage.setPointerCapture(e.pointerId);
      }
    }, {passive:true});
    var clear = function(){ cur = null; curSpeed = 0; holdTimer = null; };
    var release = function(e){
      if (dragId !== null && e.pointerId !== dragId) return;
      var ended = dragId;
      dragId = null;
      if (ended !== null && stage.hasPointerCapture(ended)) stage.releasePointerCapture(ended);
      if (e.type === 'pointercancel'){
        if (holdTimer) clearTimeout(holdTimer);
        clear();
        return;
      }
      var left = holdUntil - performance.now();
      if (left > 0){
        if (!holdTimer) holdTimer = setTimeout(clear, left);
        return;
      }
      if (holdTimer) clearTimeout(holdTimer);
      clear();
    };
    stage.addEventListener('pointerleave', function(e){ if (dragId === null) release(e); });
    stage.addEventListener('pointercancel', release);
    stage.addEventListener('pointerup', release);
    stage.addEventListener('lostpointercapture', function(e){ if (e.pointerId === dragId) release(e); });

    /* Captions explain the two measured rings. Touch uses a brief afterglow,
       while keyboard focus stays lit; native scrolling owns caption drags. */
    var figure = cv.closest('.dialfig');
    var captions = figure ? Array.from(figure.querySelectorAll('[data-dial-highlight]')) : [];
    var captionHover = null, captionFocus = null, captionPress = null;
    var captionPointer = null, captionPulse = null, captionTimer = null;
    var captionTouchId = null, captionTouchBlocked = false, captionClient = null;
    function syncCaption(){
      var next = captionPress || captionHover || captionFocus || captionPulse;
      if (next === captionTarget) return;
      captionTarget = next;
      captions.forEach(function(button){
        button.classList.toggle('is-active', button.dataset.dialHighlight === captionTarget);
      });
      if (!raf){
        captionGlow.ticks = captionTarget === 'ticks' ? 1 : 0;
        captionGlow.bolts = captionTarget === 'bolts' ? 1 : 0;
        draw();
      }
    }
    function clearCaptionPulse(){
      if (captionTimer) clearTimeout(captionTimer);
      captionTimer = null; captionPulse = null;
    }
    function pulseCaption(kind){
      clearCaptionPulse(); captionPulse = kind; syncCaption();
      captionTimer = setTimeout(function(){ captionTimer = null; captionPulse = null; syncCaption(); }, 550);
    }
    captions.forEach(function(button){
      var kind = button.dataset.dialHighlight;
      button.addEventListener('pointerenter', function(e){
        if (e.pointerType === 'touch') return;
        clearCaptionPulse(); captionHover = kind; syncCaption();
      }, {passive:true});
      button.addEventListener('pointerleave', function(e){
        if (e.pointerType === 'touch') return;
        captionHover = null; syncCaption();
      }, {passive:true});
      button.addEventListener('focus', function(){
        if (button.matches(':focus-visible')){ captionFocus = kind; syncCaption(); }
      });
      button.addEventListener('blur', function(){ captionFocus = null; syncCaption(); });
      button.addEventListener('pointerdown', function(e){
        if (e.pointerType === 'touch') return;
        clearCaptionPulse(); captionFocus = null;
        if (e.isPrimary !== false && e.pointerType !== 'mouse'){
          captionPointer = e.pointerId; captionPress = kind;
        }
        syncCaption();
      }, {passive:true});
      button.addEventListener('pointermove', function(e){
        if (e.pointerId !== captionPointer) return;
        var box = button.getBoundingClientRect();
        captionPress = e.clientX >= box.left && e.clientX <= box.right &&
          e.clientY >= box.top && e.clientY <= box.bottom ? kind : null;
        syncCaption();
      }, {passive:true});
      button.addEventListener('click', function(){ pulseCaption(kind); });
    });
    function releaseCaption(e){
      if (e.pointerId !== captionPointer) return;
      var kind = captionPress;
      captionPress = null; captionPointer = null;
      if (e.type === 'pointerup' && kind) pulseCaption(kind);
      else { clearCaptionPulse(); syncCaption(); }
    }
    window.addEventListener('pointerup', releaseCaption, {passive:true});
    window.addEventListener('pointercancel', releaseCaption, {passive:true});

    /* A native pan cancels pointer events, but touch events keep their original
       target. Hit-test the current finger position so slides can enter either
       label, cross between them, and keep working while the page scrolls. */
    function trackCaptionTouch(touch){
      captionClient = {clientX:touch.clientX, clientY:touch.clientY};
      var hit = document.elementFromPoint(touch.clientX, touch.clientY);
      var button = hit && hit.closest ? hit.closest('[data-dial-highlight]') : null;
      captionPress = captions.indexOf(button) >= 0 ? button.dataset.dialHighlight : null;
      syncCaption();
    }
    function endCaptionTouch(afterglow){
      var kind = captionPress;
      captionTouchId = null; captionClient = null; captionPress = null;
      if (afterglow && kind) pulseCaption(kind);
      else { clearCaptionPulse(); syncCaption(); }
    }
    function clearCaptionInput(){
      captionHover = captionFocus = captionPress = captionPointer = null;
      captionTouchId = null; captionClient = null; captionTouchBlocked = false;
      clearCaptionPulse(); syncCaption();
    }
    if (captions.length){
      document.addEventListener('touchstart', function(e){
        clearCaptionPulse(); captionHover = captionFocus = captionPointer = null;
        if (e.touches.length !== 1){
          captionTouchBlocked = true; endCaptionTouch(false); return;
        }
        captionTouchBlocked = false; captionTouchId = e.touches[0].identifier;
        trackCaptionTouch(e.touches[0]);
      }, {passive:true,capture:true});
      document.addEventListener('touchmove', function(e){
        if (e.touches.length !== 1){
          captionTouchBlocked = true; endCaptionTouch(false); return;
        }
        if (captionTouchBlocked || captionTouchId === null) return;
        var touch = e.touches[0];
        if (touch.identifier === captionTouchId) trackCaptionTouch(touch);
      }, {passive:true,capture:true});
      document.addEventListener('touchend', function(e){
        captionTouchBlocked = e.touches.length > 0;
        endCaptionTouch(!captionTouchBlocked);
      }, {passive:true,capture:true});
      document.addEventListener('touchcancel', function(e){
        captionTouchBlocked = e.touches.length > 0; endCaptionTouch(false);
      }, {passive:true,capture:true});
      document.addEventListener('scroll', function(){
        if (captionTouchId !== null && captionClient && !captionTouchBlocked) trackCaptionTouch(captionClient);
      }, {passive:true,capture:true});
      document.addEventListener('visibilitychange', function(){ if (document.hidden) clearCaptionInput(); });
    }
    window.addEventListener('blur', clearCaptionInput);
  }

  /* The rect read is the other half of the same bill as the style reads above:
     getBoundingClientRect forces a layout flush, and fit() ran from draw(),
     once per frame, on two dials. The dial's box only moves on a resize or a
     font load, so measure on a flag too. setTransform stays unconditional and
     costs no flush, and it has to, because a reallocation clears it. */
  var boxDirty = true, dpr = 1;
  function fit(){
    if (boxDirty){
      boxDirty = false;
      var r = cv.getBoundingClientRect();
      size = Math.max(minSize, r.width || 320);
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      /* Assigning canvas.width or canvas.height destroys and reallocates the
         backing store even when the value is unchanged. That was 120 full
         canvas reallocations a second, which is what iOS Safari runs out of
         memory on while it is also rasterizing the page at a pinch-zoom
         scale. Reallocate only on a real size change. */
      var w = Math.floor(size * dpr), h = w;
      if (cv.width !== w || cv.height !== h){ cv.width = w; cv.height = h; }
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  function draw(step){
    if (!(step > 0)) step = 1;
    fit();
    if (skinDirty) readSkin();
    var A = skinA, HOT = skinHot, INK = skinInk, dark = skinDark;
    var R = size * 0.385;
    var captionNow = performance.now();
    var captionEase = reduce ? 1 : 1 - Math.exp(-(captionNow - captionTime) / 100);
    captionTime = captionNow;
    ['ticks', 'bolts'].forEach(function(kind){
      var target = captionTarget === kind ? 1 : 0;
      captionGlow[kind] += (target - captionGlow[kind]) * captionEase;
      if (Math.abs(target - captionGlow[kind]) < 0.001) captionGlow[kind] = target;
    });
    ctx.clearRect(0, 0, size, size);
    ctx.save(); ctx.translate(size/2, size/2);

    var face = ctx.createRadialGradient(-R*0.35, -R*0.4, R*0.05, 0, 0, R);
    face.addColorStop(0, dark ? 'rgba(214,240,255,.05)' : 'rgba(255,255,255,.92)');
    face.addColorStop(0.55, dark ? 'rgba(214,240,255,.013)' : 'rgba(255,255,255,.4)');
    face.addColorStop(1, dark ? 'rgba(0,0,0,.45)' : 'rgba(60,72,90,.22)');
    ctx.beginPath(); ctx.arc(0, 0, R*0.97, 0, TAU); ctx.fillStyle = face; ctx.fill();

    [0.97, 0.885, 0.70, 0.40].forEach(function(k, i){
      ctx.beginPath(); ctx.arc(0, 0, R*k, 0, TAU);
      ctx.strokeStyle = rgba(INK, i === 0 ? (dark ? .42 : .60) : (dark ? .22 : .36));
      ctx.lineWidth = i === 0 ? 1.4 : 1; ctx.stroke();
    });

    ctx.save(); ctx.rotate(spin * 0.55);
    var tickGlow = captionGlow.ticks;
    ctx.shadowColor = rgba(A, .8); ctx.shadowBlur = 8 * tickGlow;
    for (var i = 0; i < 52; i++){
      var a = (i/52)*TAU - Math.PI/2, major = i % 13 === 0;
      var r1 = R*0.905, r2 = R*((major ? 0.955 : 0.935) + (major ? .01 : .025)*tickGlow);
      ctx.beginPath();
      ctx.moveTo(Math.cos(a)*r1, Math.sin(a)*r1);
      ctx.lineTo(Math.cos(a)*r2, Math.sin(a)*r2);
      /* A tick drawn 1px wide in a 120px space is a fifth of a pixel once the
         header displays it at 26. Compact keeps all 52 ticks and the 13-major
         rhythm, but paints them in accent and thickens them, so the rim still
         reads blue at the size it is actually shown. */
      ctx.strokeStyle = compact ? (major ? rgba(A, 1) : rgba(A, .60))
                                : (tickGlow > .01 ? rgba(A, major ? .92 + .08*tickGlow : .5 + .5*tickGlow) : (major ? rgba(A, .92) : rgba(INK, .5)));
      ctx.lineWidth = compact ? (major ? 3 : 1.7) : (major ? 2 : 1) + 1.7*tickGlow; ctx.stroke();
    }
    /* No index mark on the rim. One was added here on 2026-08-28 to break the
       ring's 52-fold symmetry, which is what made the header dial look frozen,
       and removed the same day on author instruction ("remove the orange tick").
       The symmetry problem is real and did not go away with it, so the motion
       cue moved to the CORE instead, which is 1-fold already and needs no mark
       added to the face. See the conic rotation below. */
    ctx.restore();

    ctx.save(); ctx.rotate(-spin * 0.32);
    for (var b = 0; b < 19; b++){
      var ab = (b/19)*TAU - Math.PI/2;
      /* the bolt's angle in unrotated space, so it can be compared to the contact */
      if (cur){
        /* the bolt's real position, then a distance test against the cursor: an
           angle test alone dinged every bolt on the same bearing from the centre */
        var abs = ab - spin * 0.32;
        var hx = Math.cos(abs) * R * 0.795, hy = Math.sin(abs) * R * 0.795;
        var mdx = (cur.x - size/2) - hx, mdy = (cur.y - size/2) - hy;
        /* A FINGER CANNOT FIND A 6px DISC, the same fault the rim band already
           carries a coarse branch for. 0.028R at 1.9 is a 6.0px radius on the
           295px dial a 390px phone renders, against a contact patch tens of
           pixels across, so a drag crossed the bolts and dinged nothing. The
           bolts sit at 0.795R, which puts 29.8px between neighbours there, so
           the coarse target is capped just under half that: it is reachable by
           touch and still cannot light two bolts at once. */
        var boltHit = R * 0.028 * (COARSE_DIAL ? 4.5 : 1.9);
        if (Math.sqrt(mdx*mdx + mdy*mdy) < boltHit) boltDing[b] = 1;
      }
      var bx = Math.cos(ab)*R*0.795, by = Math.sin(ab)*R*0.795,
          br = R*(compact ? 0.045 : 0.028);
      var g = ctx.createRadialGradient(bx - br*0.4, by - br*0.5, 0, bx, by, br);
      g.addColorStop(0, rgba(HOT, .88)); g.addColorStop(1, rgba(A, .42));
      ctx.beginPath(); ctx.arc(bx, by, br, 0, TAU); ctx.fillStyle = g; ctx.fill();
      ctx.strokeStyle = rgba(A, .75); ctx.lineWidth = 1; ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(bx - Math.cos(ab)*br*0.55, by - Math.sin(ab)*br*0.55);
      ctx.lineTo(bx + Math.cos(ab)*br*0.55, by + Math.sin(ab)*br*0.55);
      ctx.strokeStyle = dark ? 'rgba(0,0,0,.55)' : 'rgba(30,40,55,.4)'; ctx.stroke();
      /* the ding: a teal ring that rings out and fades */
      var dv = Math.max(boltDing[b], captionGlow.bolts);
      if (dv > 0.02){
        var dr = br * (1.5 + (1 - dv) * 2.6);
        ctx.beginPath(); ctx.arc(bx, by, dr, 0, TAU);
        ctx.strokeStyle = rgbaA(TEAL, 0.7 * dv); ctx.lineWidth = 1.6 * dv; ctx.stroke();
        var dg = ctx.createRadialGradient(bx, by, 0, bx, by, br * 2.2);
        dg.addColorStop(0, rgbaA(TEAL_PALE, 0.75 * dv));
        dg.addColorStop(1, rgbaA(TEAL, 0));
        ctx.fillStyle = dg;
        ctx.beginPath(); ctx.arc(bx, by, br * 2.2, 0, TAU); ctx.fill();
      }
      boltDing[b] = boltDing[b] > 0.02 ? boltDing[b] * Math.pow(0.9, step) : 0;
    }
    ctx.restore();

    ctx.save(); ctx.rotate(spin * 0.18);
    /* the spokes are decorative grey and only muddy the mark at header size */
    for (var q = 0; q < (compact ? 0 : 4); q++){
      ctx.save(); ctx.rotate(q*(TAU/4) + Math.PI/4);
      ctx.beginPath();
      ctx.moveTo(R*0.42, -R*0.028); ctx.lineTo(R*0.865, -R*0.013);
      ctx.lineTo(R*0.865,  R*0.013); ctx.lineTo(R*0.42,  R*0.028);
      ctx.closePath();
      ctx.fillStyle = rgba(INK, dark ? .16 : .22); ctx.fill();
      ctx.strokeStyle = rgba(INK, .3); ctx.lineWidth = 1; ctx.stroke();
      ctx.restore();
    }
    ctx.restore();

    /* the well: the black-hole read, a deep recess with a bright event rim */
    var well = ctx.createRadialGradient(0, 0, R*0.02, 0, 0, R*0.40);
    well.addColorStop(0, dark ? 'rgba(0,0,0,.92)' : 'rgba(30,40,55,.34)');
    well.addColorStop(0.72, dark ? 'rgba(0,0,0,.55)' : 'rgba(30,40,55,.12)');
    well.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.beginPath(); ctx.arc(0, 0, R*0.40, 0, TAU); ctx.fillStyle = well; ctx.fill();
    /* AUTHOR, 2026-08-27: "tokenization systems block rainbow orb and disc icon
       are duplicative. Combine all." The header carried two round marks side by
       side: the brand's dark-rainbow orb (styles.css header .brand a
       strong::before) and this dial. Rather than drop either, the orb becomes
       the dial's CORE, so one mark carries both. The five stops are the site's
       own accent rotation, copied from that rule, not a new palette. CSS conic
       0deg points up and canvas 0rad points right, hence the -90deg. */
    if (compact && ctx.createConicGradient){
      /* AUTHOR, 2026-08-28: "the rainbow colors dont look like they fit the
         rest of the brand identity." They did not: the old five stops were
         navy, VIOLET, ROSE, amber, teal, and violet and rose appear nowhere
         else on this site. The brand is three colours with meanings already
         attached, --brand-blue #2563eb (Track A), --brand-teal #0d9488
         (Track B) and --brand-gold, so the core is built from those and their
         teal-400 companion. Blue through teal is the short hop, gold is the
         single glint, and blue closes the circle. */
      /* THE CORE IS THE MOTION CUE, now that the rim carries no index.
         The ring cannot supply one: 52 evenly spaced ticks look identical every
         6.923 degrees, so it reads as frozen at any speed (measured: frame
         difference rose to 5.9/255 then fell back to 1.06 as the pattern
         re-aligned). This gradient has three distinct brand colours and ONE of
         each, so rotating it is unambiguous movement with nothing added to the
         face. spin*0.55 matches the tick layer, so core and rim turn together
         rather than reading as two mechanisms. */
      var orb = ctx.createConicGradient((200 - 90) * Math.PI / 180 + spin * 0.55, 0, 0);
      orb.addColorStop(0,    '#2563eb'); orb.addColorStop(0.28, '#0d9488');
      orb.addColorStop(0.52, '#2dd4bf'); orb.addColorStop(0.78, '#a16207');
      orb.addColorStop(1,    '#2563eb');
      ctx.beginPath(); ctx.arc(0, 0, R*0.185, 0, TAU);
      ctx.fillStyle = orb; ctx.fill();
      /* the orb's specular highlight, top-left, as in the CSS original */
      var spec = ctx.createRadialGradient(-R*0.055, -R*0.065, 0, 0, 0, R*0.185);
      spec.addColorStop(0,    'rgba(255,255,255,.55)');
      spec.addColorStop(0.28, 'rgba(255,255,255,.10)');
      spec.addColorStop(0.62, 'rgba(255,255,255,0)');
      ctx.beginPath(); ctx.arc(0, 0, R*0.185, 0, TAU);
      ctx.fillStyle = spec; ctx.fill();
    }
    ctx.beginPath(); ctx.arc(0, 0, R*0.185, 0, TAU);
    ctx.strokeStyle = rgba(A, compact ? .95 : .55);
    ctx.lineWidth = compact ? 2.6 : 1.2; ctx.stroke();
    var halo = ctx.createRadialGradient(0, 0, R*0.185, 0, 0, R*0.30);
    halo.addColorStop(0, rgba(HOT, .22)); halo.addColorStop(1, rgba(HOT, 0));
    ctx.beginPath(); ctx.arc(0, 0, R*0.30, 0, TAU); ctx.fillStyle = halo; ctx.fill();

    /* hover glow, held INSIDE the inner ring so the core lights rather than the disc */
    coreGlow = cur ? Math.min(1, coreGlow + 0.07 * step) : Math.max(0, coreGlow - 0.045 * step);
    if (coreGlow > 0.01){
      var cg2 = ctx.createRadialGradient(0, 0, 0, 0, 0, R*0.185);
      cg2.addColorStop(0,   rgba(HOT, 0.272 * coreGlow));
      cg2.addColorStop(0.55, rgba(A,  0.16 * coreGlow));
      cg2.addColorStop(1,   rgba(A, 0));
      ctx.fillStyle = cg2;
      ctx.beginPath(); ctx.arc(0, 0, R*0.185, 0, TAU); ctx.fill();
      /* the barrier ring itself brightens a touch */
      ctx.beginPath(); ctx.arc(0, 0, R*0.185, 0, TAU);
      ctx.strokeStyle = rgba(HOT, 0.24 * coreGlow); ctx.lineWidth = 1.6; ctx.stroke();
    }

    /* is the cursor riding the rim? */
    var contact = false;
    if (cur){
      var ddx = cur.x - size/2, ddy = cur.y - size/2;
      var dd = Math.sqrt(ddx*ddx + ddy*ddy);
      /* A FINGER CANNOT FIND A 39px RING. The mouse band is 0.84R to 1.04R,
         which on the 505px hero dial is r 163 to 202: twenty percent of the
         radius, about 39px wide. That is a fine mouse target and an impossible
         touch one, and "drag around the edges" naturally means the OUTER edge of
         the canvas, which sits outside it entirely (measured: a drag at r=212
         registers nothing, r=197 registers). Coarse pointers get 0.62R to 1.28R,
         about 130px, which a fingertip can land on while still excluding the
         core and its bolts. The mouse path keeps its precision. */
      var rimIn = COARSE_DIAL ? 0.62 : 0.84, rimOut = COARSE_DIAL ? 1.28 : 1.04;
      if (dd > R*rimIn && dd < R*rimOut){ contact = true; grindA = Math.atan2(ddy, ddx); }
    }
    if (contact && !reduce){
      grind = Math.min(1, grind + 0.2 * step);
      /* angular travel since the last frame, wrapped into [-PI, PI] */
      if (lastA !== null){
        var da = grindA - lastA;
        while (da >  Math.PI) da -= TAU;
        while (da < -Math.PI) da += TAU;
        if (Math.abs(da) > 0.004){ grindDir = da > 0 ? 1 : -1; dirHeld = 1; }
        /* AUTHOR, 2026-08-28: the sparks fired while the cursor merely SAT on
           the rim. Two faults, and they compounded. (1) grindDir was sticky: it
           was set on movement and never cleared, and `against` read it alone,
           so one counterclockwise flick left the wheel biting forever on a
           motionless pointer. dirHeld decays four times faster now and takes
           grindDir to neutral with it. (2) Emission was gated on CONTACT, not
           on travel, and the rate floor was 4 against / 1.2 with, so
           `1 + random*rate` threw at least one spark per frame at zero cursor
           speed. Cutting metal is work: no travel, no sparks. */
        else { dirHeld = Math.max(0, dirHeld - 0.16 * step); if (dirHeld === 0) grindDir = 0; }
      }
      lastA = grindA;
      /* actively travelling, not resting. Held briefly so a pause between two
         pointermove events inside one frame does not strobe the effect off. */
      gMoving = dirHeld > 0.25;
      var against = gMoving && grindDir < 0;

      var ex = Math.cos(grindA)*R*0.945, ey = Math.sin(grindA)*R*0.945;
      /* against the spin throws far more material than riding with it */
      if (against) strike = Math.min(1, strike + 0.55);
      if (gMoving){
        var rate = against ? (4 + curSpeed*2.4) : (1.2 + curSpeed*0.9);
        /* the per-frame count, owed per 60 Hz frame: a fast display pays it in
           fractions and a slow one in lumps, so sparks per second hold */
        sparkDebt += (1 + ((Math.random() * rate) | 0)) * step;
        var n = sparkDebt | 0; sparkDebt -= n;
        for (var q2 = 0; q2 < n && sparks.length < SPARK_MAX; q2++){
          var tang = grindA + Math.PI/2;
          var sp = against ? (2.0 + Math.random() * (4.6 + curSpeed*1.5))
                           : (1.1 + Math.random() * (2.6 + curSpeed));
          var spread = (Math.random() - 0.5) * (against ? 1.35 : 0.8);
          sparks.push({ x:ex, y:ey, px:ex, py:ey,
                        vx: Math.cos(tang + spread)*sp, vy: Math.sin(tang + spread)*sp,
                        life:1, hot: against, arc: against ? (Math.random() < 0.45) : true,
                        decay: against ? (0.018 + Math.random()*0.035)
                                       : (0.036 + Math.random()*0.055) });
        }
      }
    } else {
      grind = Math.max(0, grind - 0.055 * step);
      lastA = null; gMoving = false; grindDir = 0; dirHeld = 0;
    }

    if (grind > 0.015){
      /* a resting cursor gets the soft contact glow; the bite, its teal arc and
         the hot core belong to travel, same rule as the sparks. */
      var bite = gMoving && grindDir < 0;
      var coreC = bite ? YEL : TEAL_PALE, edgeC = bite ? RED : TEAL;
      var rad = R * (bite ? 0.155 : 0.10);
      var gx = Math.cos(grindA)*R*0.945, gy = Math.sin(grindA)*R*0.945;
      var gg = ctx.createRadialGradient(gx, gy, 0, gx, gy, rad);
      gg.addColorStop(0, rgbaA(coreC, (bite ? 0.85 : 0.5)*grind));
      gg.addColorStop(0.4, rgbaA(edgeC, (bite ? 0.42 : 0.22)*grind));
      gg.addColorStop(1, rgbaA(edgeC, 0));
      ctx.fillStyle = gg;
      ctx.beginPath(); ctx.arc(gx, gy, rad, 0, TAU); ctx.fill();
      /* the arc igniting: a teal core that lives only a few frames per strike */
      if (bite && strike > 0.02){
        var sr = R * 0.052 * (0.7 + strike * 0.6);
        var sg = ctx.createRadialGradient(gx, gy, 0, gx, gy, sr);
        sg.addColorStop(0, rgbaA(TEAL_PALE, 0.95 * strike));
        sg.addColorStop(0.55, rgbaA(TEAL, 0.6 * strike));
        sg.addColorStop(1, rgbaA(TEAL, 0));
        ctx.fillStyle = sg;
        ctx.beginPath(); ctx.arc(gx, gy, sr, 0, TAU); ctx.fill();
      }
      var arc = (bite ? 0.085 : 0.045) * grind;
      ctx.beginPath();
      ctx.arc(0, 0, R*0.945, grindA - arc, grindA + arc);
      ctx.strokeStyle = rgbaA(coreC, (bite ? 0.95 : 0.7)*grind);
      ctx.lineWidth = bite ? 3.2 : 2.2; ctx.stroke();
    }

    ctx.lineCap = 'round';
    var damp = Math.pow(0.986, step);
    for (var si = sparks.length - 1; si >= 0; si--){
      var sk = sparks[si];
      sk.px = sk.x; sk.py = sk.y;
      sk.vy += 0.058 * step;
      sk.vx *= damp; sk.vy *= damp;
      sk.x += sk.vx * step; sk.y += sk.vy * step;
      sk.life -= sk.decay * step;
      if (sk.life <= 0){ sparks.splice(si, 1); continue; }
      ctx.beginPath();
      ctx.moveTo(sk.px, sk.py); ctx.lineTo(sk.x, sk.y);
      /* against the spin the rim throws hot metal AND a cold arc side by side;
         riding with it is teal only */
      var c0, c1;
      if (!sk.hot){ c0 = TEAL_PALE; c1 = TEAL; }
      else if (sk.arc){ c0 = TEAL;  c1 = ROYAL; }
      else { c0 = YEL; c1 = RED; }
      var mixT = 1 - sk.life;
      ctx.strokeStyle = rgbaA([Math.round(c0[0]*(1-mixT)+c1[0]*mixT),
                               Math.round(c0[1]*(1-mixT)+c1[1]*mixT),
                               Math.round(c0[2]*(1-mixT)+c1[2]*mixT)],
                              Math.min(1, sk.life * (sk.hot ? 1.9 : 1.4)));
      ctx.lineWidth = Math.max(0.6, sk.life * (sk.hot ? 2.4 : 1.6));
      ctx.stroke();
    }
    ctx.lineCap = 'butt';

    ctx.restore();
  }
  /* grinding drags the wheel: it turns faster while the cursor is on it */
  function frame(timestamp){
    var now = typeof timestamp === 'number' ? timestamp : performance.now();
    var step = previousFrame == null ? 1 : Math.min(3, Math.max(0, (now - previousFrame) / DIAL_FRAME_MS));
    previousFrame = now;
    /* against the rotation the friction fights it and the rim stalls; with it,
       a light assist. The wheel can be dragged to a standstill but not spun
       backwards fast. */
    strike *= Math.pow(0.78, step);
    /* the pointer heats only while the rim is actually being cut */
    var wantGrind = grind > 0.12;
    if (wantGrind !== cv.classList.contains('grinding')){
      cv.classList.toggle('grinding', wantGrind);
      if (stage) stage.classList.toggle('grinding', wantGrind);
    }
    var drag = grindDir < 0 ? -grind * 0.0052 : grind * 0.0032;
    /* ANGULAR velocity is scale-free; PERCEIVED motion is not. The hero figure
       turns its tick layer at spin*0.55, about 3 degrees a second, and at 320px
       a rim feature therefore travels roughly 8px a second, which reads as a
       slow instrument. The header mounts the same numbers at 40px, where the
       rim radius is ~18px and that same 3 degrees a second moves a tick 0.95px
       a second: under one pixel, which is why the mark looked frozen unless you
       zoomed in (author, 2026-08-28). Compact scales the step so the rim moves
       at a comparable PIXEL rate instead of a comparable angular one. 5.2x puts
       the tick layer near 5px/s at 40px and one revolution at about 22s; at
       60fps that is ~26 frames per tick period, well clear of strobing. */
    spin += Math.max(-0.0012, 0.0016 * SPIN_SCALE + drag) * step;
    draw(step);
    raf = awake() ? requestAnimationFrame(frame) : 0;
  }

  /* Same reasoning as the hero field: a dial scrolled off the screen, or in a
     hidden tab, is painting 52 ticks, 19 bolts, four gradients and up to 340
     sparks for nobody, and it was doing it right through the pinch that killed
     the tab. Nothing here keys on zoom. The header dial is sticky, so it stays
     intersecting and keeps turning; it is the 505px hero dial that stops. */
  var raf = 0, seen = true;
  function awake(){ return seen && !document.hidden && !reduce; }
  function start(){ if (!raf && awake()) raf = requestAnimationFrame(frame); }
  function stop(){
    if (raf){ cancelAnimationFrame(raf); raf = 0; }
    previousFrame = null;
    /* Tab navigation can scroll the dial away halfway through a fade.
       Finish the caption response before pausing so it resumes cleanly. */
    var ticks = captionTarget === 'ticks' ? 1 : 0, bolts = captionTarget === 'bolts' ? 1 : 0;
    if (captionGlow.ticks !== ticks || captionGlow.bolts !== bolts){
      captionGlow.ticks = ticks; captionGlow.bolts = bolts; draw();
    }
  }
  if (window.IntersectionObserver){
    new IntersectionObserver(function(es){
      seen = es[0].isIntersecting;
      seen ? start() : stop();
    }, { threshold: 0 }).observe(cv);
  }
  document.addEventListener('visibilitychange', function(){
    document.hidden ? stop() : start();
  });
  /* Reduced motion can change while the page is open. The hero field follows
     it; both dials read it once at load, so turning it on left their loops
     running and turning it off left them still until a reload. Entering it
     settles to what a reduced-motion load draws: no sparks in flight and no
     grind left over from a drag. */
  function refreshMotion(){
    reduce = motionQuery.matches;
    if (reduce){
      stop();
      sparks.length = 0; sparkDebt = 0; grind = 0; strike = 0; gMoving = false;
      draw();
    } else start();
  }
  if (motionQuery.addEventListener) motionQuery.addEventListener('change', refreshMotion);
  else if (motionQuery.addListener) motionQuery.addListener(refreshMotion);

  /* This listener is the residual the 2026-08-28 fix left behind. It guarded
     the canvas REALLOCATION but left the redraw itself on an unthrottled
     resize, and draw() is the expensive half: iOS fires resize continuously
     through a pinch, so a two-second gesture ran ~120 full dial repaints per
     dial on top of the animation loop already running. Measured at 390x844
     dpr3, 120 resize events scheduled 16ms apart took 6,039ms of wall clock
     instead of 1,920, i.e. the main thread was saturated more than 3x over.
     The dial's layout box does not move during a pinch, so every one of those
     repaints was redundant. Settle first, and only then re-measure and paint. */
  var reTimer = null;
  window.addEventListener('resize', function(){
    if (reTimer) clearTimeout(reTimer);
    reTimer = setTimeout(function(){
      reTimer = null; boxDirty = true; skinDirty = true;
      draw();
    }, 200);
  }, { passive: true });
  if (document.fonts && document.fonts.ready){
    document.fonts.ready.then(function(){ boxDirty = true; });
  }
  reduce ? draw() : start();
}

/* the homepage figure, unchanged: full instrument, no options */
vaultMountDial(document.getElementById('dial'));


/* ══ 11. INTERIOR HEADER: THE BLUE DIAL ══════════════════════════════════════
   The homepage header carries an animated brand mark; the interior chrome
   carries none. Measured across the 50 pages that load vault.css: 0 of 50 have
   a .brand-mark, 50 of 50 have .brand. So there is no header animation on any
   interior page today, and the author's request ("the Header animation on all
   pages should be the blue dial") is a gap to fill rather than a swap.

   The same dial the homepage figure draws is mounted here in compact form, so
   the two never drift apart: one instrument, two sizes. It is decorative, so
   it is aria-hidden and sits inside the existing brand link rather than adding
   a new focus stop. */
(function(){
  var brand = document.querySelector('header .brand');
  if (!brand) return;
  /* the homepage already has its own animated mark; never double up */
  if (document.querySelector('header .brand-mark')) return;
  if (typeof vaultMountDial !== 'function') return;

  /* Mount on .brand, NOT on the <a> inside it. Measured on the interior chrome:
     .brand is flex-direction:row / align-items:center, but .brand a is
     flex-direction:COLUMN, so a canvas inserted into the link becomes a row
     stacked ABOVE the wordmark instead of an instrument beside it.

     Prefer the canvas the header partial already carries. Inserting a fresh
     canvas here was the site's largest layout shift (CLS 0.96 to 1.98 on every
     interior page, 2026-10-12 audit): a canvas created without dimensions lays
     out at 300x150 until fit() sizes it, so the whole page moved twice after
     first paint. The partial's static canvas has its box from the first
     paint, and mounting into it moves nothing. */
  var cv = brand.querySelector('canvas.vault-headdial');
  if (!cv){
    if (document.querySelector('.vault-headdial')) return;
    cv = document.createElement('canvas');
    cv.className = 'vault-headdial';
    cv.width = 120; cv.height = 120;
    cv.setAttribute('aria-hidden', 'true');
    brand.insertBefore(cv, brand.firstChild);
  }
  vaultMountDial(cv, { compact: true });
})();


/* ══ 12. PAGE KICKER: DARK RAINBOW + BLACK HOLE ══════════════════════════════
   Author: "'FRAMEWORKS' shouldn't be blue, it should be dark rainbow with
   black hole animation." The kicker is colour:var(--accent) on every subpage,
   so the complaint is sitewide, not specific to one page.

   The text sits as a bare text node beside .kicker-dot, and a gradient cannot
   be clipped to a bare text node, so wrap it once here. The dot becomes the
   black hole; the CSS carries both treatments. */
(function(){
  var kickers = document.querySelectorAll('.kicker--subpage');
  for (var i = 0; i < kickers.length; i++){
    var k = kickers[i];
    if (k.querySelector('.kicker-text')) continue;
    var moved = false;
    var nodes = Array.prototype.slice.call(k.childNodes);
    var span = document.createElement('span');
    span.className = 'kicker-text';
    for (var n = 0; n < nodes.length; n++){
      var node = nodes[n];
      /* only bare text and inline markup that is not the dot itself */
      if (node.nodeType === 3 && !node.nodeValue.trim()) continue;
      if (node.nodeType === 1 && node.classList.contains('kicker-dot')) continue;
      span.appendChild(node);
      moved = true;
    }
    if (moved) k.appendChild(span);
    /* Rest each page on its OWN band of the spectrum. Under reduced motion the
       CSS animation never runs, so a shared start would put every subpage back
       on the blue the author rejected. Seeding the offset from the kicker's own
       text is deterministic (Overview always lands where Overview lands, across
       loads and across pages) and needs no per-page markup. The 520% ramp holds
       three stops now, not five, because the ramp is the brand's three colours.
       The buckets are MEASURED, not stepped: hue does not move at a constant
       rate along the ramp, so an evenly-spaced bucket can land on a cliff. Each
       of these was read off a hue-versus-offset sweep of the rendered text at
       13% steps and sits on a FLAT stretch, which is what the CSS breathe
       depends on. They render blue 216, teal 185 and gold 43. Re-derive rather
       than nudge if the stops change; the mapping is not guessable from them.
       It IS independent of word length, since background-position percentages
       are relative, so one page's sweep generalises to all of them. */
    var BUCKETS = [117, 208, 175];
    /* PINNED beats the hash. The author ruled on one word BY NAME ("'FRAMEWORKS'
       shouldn't be blue"), and a hash has no way to know that. Pinning it is
       honest; tuning the hash constant until that one word moved would be the
       same fix, undocumented and liable to silently re-break the next time a
       page title changes. */
    var PINNED = { FRAMEWORKS: 175 };
    var label = (span.textContent || k.textContent || '').trim().toUpperCase();
    var h = 0;
    for (var q = 0; q < label.length; q++) h = (h * 31 + label.charCodeAt(q)) % 100003;
    var off = PINNED[label];
    if (off == null) off = BUCKETS[h % BUCKETS.length];
    k.style.setProperty('--kicker-offset', off + '%');
    k.classList.add('kicker--vault');
  }
})();


/* ══ 13. WRAPPED-ROW TOC DIVIDERS ════════════════════════════════════════════
   The between-item rules are drawn as an ::before on every item after the
   first, which is correct on one row and wrong the moment the list wraps: the
   first item of every SUBSEQUENT row also shows a leading rule, hanging off
   nothing. ":first-child" only ever suppresses the first item of the whole
   list, which is why the existing rule did not fix it.

   A wrapped row's first item is not expressible in CSS, so tag it here by
   comparing offsetTop, and let the stylesheet suppress the rule on the tag. */
(function(){
  var lists = document.querySelectorAll('.page-toc-list');
  if (!lists.length) return;

  function tag(){
    for (var i = 0; i < lists.length; i++){
      var items = lists[i].querySelectorAll(':scope > a');
      var lastTop = null;
      for (var j = 0; j < items.length; j++){
        var a = items[j];
        var top = a.offsetTop;
        /* sub-pixel row jitter is not a new row */
        var isRowFirst = (lastTop === null) || (top - lastTop > 2);
        a.classList.toggle('is-row-first', isRowFirst);
        if (isRowFirst) lastTop = top;
      }
    }
  }

  tag();
  window.addEventListener('resize', tag, {passive:true});
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(tag);
})();
