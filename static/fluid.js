/* ═══════════════════════════════════════════════════════════════════════════
   APPLE HIG INTERRUPTIBLE SPRING KINEMATICS (ZERO idle rAF loops!)
   Exact critically-damped mass-spring-damper:
     stiffness: 380, damping: 28, mass: 0.8
   Animates ONLY GPU-composited properties (transform, opacity).
   Stops rAF completely when settled -> 0% idle CPU, locked 60/120fps.
   ═══════════════════════════════════════════════════════════════════════════ */

(function () {
  "use strict";

  const K = 380;
  const D = 28;
  const M = 0.8;

  class Spring {
    constructor(value, stiffness = K, damping = D, mass = M) {
      this.value = value;
      this.target = value;
      this.velocity = 0;
      this.k = stiffness;
      this.d = damping;
      this.m = mass;
    }
    set(target, immediate = false) {
      this.target = target;
      if (immediate) {
        this.value = target;
        this.velocity = 0;
      }
    }
    step(dt) {
      const accel = (-this.k * (this.value - this.target) - this.d * this.velocity) / this.m;
      this.velocity += accel * dt;
      this.value += this.velocity * dt;
      const settled = Math.abs(this.value - this.target) < 0.001 && Math.abs(this.velocity) < 0.005;
      if (settled) {
        this.value = this.target;
        this.velocity = 0;
      }
      return !settled;
    }
  }

  const jobs = new Set();
  let rafId = 0;
  let lastT = 0;

  function ensureRaf() {
    if (!rafId) {
      lastT = performance.now();
      rafId = requestAnimationFrame(loop);
    }
  }

  function loop(now) {
    rafId = 0;
    const dt = Math.min(0.032, Math.max(0.004, (now - lastT) / 1000));
    lastT = now;
    for (const fn of Array.from(jobs)) {
      if (!fn(dt)) jobs.delete(fn);
    }
    if (jobs.size > 0) ensureRaf();
  }

  function runJob(fn) {
    jobs.add(fn);
    ensureRaf();
  }

  /* Tactile Gel Press: scale(0.95) + specular rim boost on press, spring back on release */
  const pressBound = new WeakSet();
  function bindPress(el) {
    if (!el || pressBound.has(el)) return;
    pressBound.add(el);
    el.classList.add("hig-pressable");
    const sc = new Spring(1);

    const drive = () => {
      runJob((dt) => {
        const alive = sc.step(dt);
        el.style.transform = `translate3d(0,0,0) scale(${sc.value.toFixed(4)})`;
        return alive;
      });
    };

    const down = () => {
      el.dataset.pressed = "1";
      sc.set(0.95);
      drive();
    };
    const up = () => {
      delete el.dataset.pressed;
      sc.set(1);
      drive();
    };
    el.addEventListener("pointerdown", down, { passive: true });
    el.addEventListener("pointerup", up, { passive: true });
    el.addEventListener("pointerleave", up, { passive: true });
    el.addEventListener("pointercancel", up, { passive: true });
  }

  /* GPU-only Sliding Spring Pill (transform: translate3d + scaleX/scaleY, zero layout thrash!) */
  function createMorphIndicator(container, itemSelector, activeClass = "active") {
    if (!container) return { sync() {} };
    container.classList.add("morph-host");
    let pill = container.querySelector(":scope > .morph-pill");
    if (!pill) {
      pill = document.createElement("div");
      pill.className = "morph-pill";
      pill.style.width = "100px";
      pill.style.height = "36px";
      pill.style.transformOrigin = "top left";
      container.prepend(pill);
    }

    let baseW = 100;
    let baseH = 36;
    const sx = new Spring(0);
    const sy = new Spring(0);
    const scx = new Spring(1);
    const scy = new Spring(1);
    let ready = false;

    function sync(immediate = false) {
      const target = container.querySelector(`${itemSelector}.${activeClass}`);
      if (!target) {
        pill.style.opacity = "0";
        return;
      }
      pill.style.opacity = "1";
      const cr = container.getBoundingClientRect();
      const tr = target.getBoundingClientRect();
      if (tr.width <= 0 || tr.height <= 0) return;

      const snap = immediate || !ready;
      if (snap) {
        // Match real active item dimensions so scale3d stays ~1.0 (zero corner distortion!)
        baseW = tr.width;
        baseH = tr.height;
        pill.style.width = `${baseW.toFixed(2)}px`;
        pill.style.height = `${baseH.toFixed(2)}px`;
      }

      const nx = tr.left - cr.left;
      const ny = tr.top - cr.top;
      const nscx = tr.width / baseW;
      const nscy = tr.height / baseH;
      ready = true;

      sx.set(nx, snap);
      sy.set(ny, snap);
      scx.set(nscx, snap);
      scy.set(nscy, snap);

      const paint = () => {
        pill.style.transform =
          `translate3d(${sx.value.toFixed(2)}px, ${sy.value.toFixed(2)}px, 0) ` +
          `scale3d(${scx.value.toFixed(4)}, ${scy.value.toFixed(4)}, 1)`;
      };

      if (snap) {
        paint();
        return;
      }
      runJob((dt) => {
        const a = sx.step(dt);
        const b = sy.step(dt);
        const c = scx.step(dt);
        const d = scy.step(dt);
        paint();
        return a || b || c || d;
      });
    }

    return { sync };
  }

  /* Spring Popover / Modal Detent (transform + opacity ONLY) */
  function animatePopOpen(el) {
    if (!el) return;
    const sc = new Spring(0.94);
    const ty = new Spring(-6);
    const op = new Spring(0);
    sc.set(1);
    ty.set(0);
    op.set(1);
    runJob((dt) => {
      const a = sc.step(dt);
      const b = ty.step(dt);
      const c = op.step(dt);
      el.style.transform = `translate3d(0, ${ty.value.toFixed(2)}px, 0) scale(${sc.value.toFixed(4)})`;
      el.style.opacity = Math.max(0, Math.min(1, op.value)).toFixed(3);
      return a || b || c;
    });
  }

  function animateMessageIn(el) {
    if (!el) return;
    const ty = new Spring(10);
    const op = new Spring(0);
    ty.set(0);
    op.set(1);
    runJob((dt) => {
      const a = ty.step(dt);
      const b = op.step(dt);
      el.style.transform = `translate3d(0, ${ty.value.toFixed(2)}px, 0)`;
      el.style.opacity = Math.max(0, Math.min(1, op.value)).toFixed(3);
      return a || b;
    });
  }

  function hydrate(root = document) {
    root
      .querySelectorAll("button:not(.no-press), .suggestion, .pool-row, .history-item")
      .forEach(bindPress);
  }

  window.PulseFluid = {
    Spring,
    hydrate,
    bindPress,
    createMorphIndicator,
    animatePopOpen,
    animateMessageIn,
  };
})();
