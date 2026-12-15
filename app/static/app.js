// Sicherheitsabfrage fuer Formulare mit data-confirm (statt Inline-JavaScript,
// damit die Content-Security-Policy kein 'unsafe-inline' braucht)
document.addEventListener("submit", function (event) {
  var button = event.submitter;  // Rueckfrage am Knopf geht vor (Formulare mit mehreren Knoepfen)
  var message = (button && button.getAttribute("data-confirm")) || event.target.getAttribute("data-confirm");
  if (message && !window.confirm(message)) {
    event.preventDefault();
  }
});

// Augen-Symbol im Passwortfeld: Passwort sichtbar machen und wieder verbergen
var EYE = "M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z";
function eyeIcon(crossed) {
  var ns = "http://www.w3.org/2000/svg";
  var svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  var shapes = [["path", { d: EYE }], ["circle", { cx: 12, cy: 12, r: 3 }]];
  if (crossed) shapes.push(["path", { d: "M3 3l18 18" }]);
  shapes.forEach(function (s) {
    var el = document.createElementNS(ns, s[0]);
    Object.keys(s[1]).forEach(function (k) { el.setAttribute(k, s[1][k]); });
    svg.appendChild(el);
  });
  return svg;
}
document.querySelectorAll('input[type="password"]').forEach(function (input) {
  var wrap = document.createElement("span");
  wrap.className = "pw";
  input.parentNode.insertBefore(wrap, input);
  wrap.appendChild(input);
  var button = document.createElement("button");
  button.type = "button";
  button.className = "eye";
  function render(show) {
    button.replaceChildren(eyeIcon(show));
    button.setAttribute("aria-label", show ? "Passwort verbergen" : "Passwort anzeigen");
    button.setAttribute("aria-pressed", String(show));
  }
  render(false);
  button.addEventListener("click", function () {
    var show = input.type === "password";
    input.type = show ? "text" : "password";
    render(show);
    input.focus();
  });
  wrap.appendChild(button);
});

// Mehrfachauswahl "Eingereihte Bilder": "Alle auswaehlen" und Zaehler
(function () {
  var all = document.querySelector("[data-select-all]");
  if (!all) return;
  var boxes = document.querySelectorAll('input[name="ids"][form="bulk"]');
  var picked = document.querySelector("[data-picked]");
  function update() {
    var n = Array.prototype.filter.call(boxes, function (b) { return b.checked; }).length;
    all.checked = n === boxes.length;
    all.indeterminate = n > 0 && n < boxes.length;
    picked.textContent = n ? n + " ausgewählt" : "";
  }
  all.addEventListener("change", function () {
    boxes.forEach(function (b) { b.checked = all.checked; });
    update();
  });
  boxes.forEach(function (b) { b.addEventListener("change", update); });
  update();
})();

// Auswahlfelder mit data-autosubmit senden ihr Formular sofort (z. B. "Drucken ab Etikett")
document.querySelectorAll("select[data-autosubmit]").forEach(function (select) {
  select.addEventListener("change", function () {
    select.form.submit();
  });
});

// Reihenfolge auf dem Etikettenbogen per Drag & Drop (Maus; Touch: kurz gedrueckt halten;
// Tastatur: Pfeiltasten verschieben, Enter speichert, Escape verwirft). Gespeichert wird ueber
// das versteckte Formular #reorder, also wie jedes andere Formular mit CSRF-Token.
(function () {
  var form = document.getElementById("reorder");
  if (!form) return;
  var live = document.createElement("span");
  live.className = "sr-only";
  live.setAttribute("aria-live", "polite");
  document.body.appendChild(live);

  function items(list) {
    return Array.prototype.filter.call(list.children, function (el) { return el.hasAttribute("data-id"); });
  }
  function save(list) {
    var ids = items(list).map(function (el) { return el.getAttribute("data-id"); });
    var queue = form.getAttribute("data-queue");
    // Bilder, die nicht in dieser Liste stehen (z. B. fuer den uebernaechsten Bogen), kommen dahinter
    var rest = queue.split(",").filter(function (id) { return id && ids.indexOf(id) < 0; });
    var order = ids.concat(rest).join(",");
    if (order === queue) return;
    form.elements.order.value = order;
    form.submit();
  }
  function place(list, el, target) {
    var all = items(list);
    list.insertBefore(el, all.indexOf(el) < all.indexOf(target) ? target.nextSibling : target);
  }
  function announce(list, el) {
    live.textContent = "Position " + (items(list).indexOf(el) + 1) + " von " + items(list).length;
  }

  document.querySelectorAll("[data-sortable]").forEach(function (list) {
    var drag = null;  // {el, x, y, active, timer}
    var dirty = false;

    function itemFrom(node) {
      var el = node && node.closest ? node.closest("[data-id]") : null;
      return el && el.parentNode === list ? el : null;
    }
    function begin(el, x, y) {
      drag = { el: el, x: x, y: y, active: false, timer: null };
    }
    function activate() {
      drag.active = true;
      drag.el.classList.add("dragging");
      list.classList.add("sorting");
    }
    function moveTo(x, y) {
      var target = itemFrom(document.elementFromPoint(x, y));
      if (target && target !== drag.el) place(list, drag.el, target);
    }
    function finish(commit) {
      if (!drag) return;
      clearTimeout(drag.timer);
      var active = drag.active;
      drag.el.classList.remove("dragging");
      list.classList.remove("sorting");
      drag = null;
      if (active) {
        if (commit) save(list);
        else location.reload();
      }
    }
    function onControl(node) {
      return node.closest("button, a, input, select, summary, form, label");
    }

    // Maus: ab 5 px Bewegung wird gezogen, ein normaler Klick bleibt ein Klick
    list.addEventListener("mousedown", function (e) {
      var el = itemFrom(e.target);
      if (!el || e.button !== 0 || onControl(e.target)) return;
      e.preventDefault();  // keine Textauswahl beim Ziehen; verhindert aber auch den Fokus, also selbst setzen
      el.focus({ preventScroll: true });
      begin(el, e.clientX, e.clientY);
    });
    document.addEventListener("mousemove", function (e) {
      if (!drag) return;
      if (!drag.active && Math.abs(e.clientX - drag.x) + Math.abs(e.clientY - drag.y) > 5) activate();
      if (drag.active) moveTo(e.clientX, e.clientY);
    });
    document.addEventListener("mouseup", function () { finish(true); });

    // Touch: erst nach 350 ms Halten ziehen, sonst scrollt die Seite ganz normal
    list.addEventListener("touchstart", function (e) {
      var el = itemFrom(e.target);
      if (!el || e.touches.length !== 1 || onControl(e.target)) return;
      var t = e.touches[0];
      begin(el, t.clientX, t.clientY);
      drag.timer = setTimeout(function () {
        if (!drag) return;
        activate();
        if (navigator.vibrate) navigator.vibrate(15);
      }, 350);
    }, { passive: true });
    list.addEventListener("touchmove", function (e) {
      if (!drag) return;
      var t = e.touches[0];
      if (!drag.active) {
        // Finger bewegt sich vor Ablauf der Haltezeit: das ist Scrollen, kein Ziehen
        if (Math.abs(t.clientX - drag.x) + Math.abs(t.clientY - drag.y) > 10) finish(false);
        return;
      }
      e.preventDefault();
      moveTo(t.clientX, t.clientY);
    }, { passive: false });
    list.addEventListener("touchend", function () { finish(true); });
    list.addEventListener("touchcancel", function () { finish(false); });
    list.addEventListener("contextmenu", function (e) { if (drag) e.preventDefault(); });

    // Tastatur
    list.addEventListener("keydown", function (e) {
      var el = itemFrom(e.target);
      if (!el || e.target !== el) return;
      var all = items(list), i = all.indexOf(el);
      if ((e.key === "ArrowLeft" || e.key === "ArrowUp") && i > 0) {
        list.insertBefore(el, all[i - 1]);
      } else if ((e.key === "ArrowRight" || e.key === "ArrowDown") && i < all.length - 1) {
        list.insertBefore(el, all[i + 1].nextSibling);
      } else if (e.key === "Enter") {
        e.preventDefault();
        save(list);
        return;
      } else if (e.key === "Escape" && dirty) {
        location.reload();
        return;
      } else {
        return;
      }
      e.preventDefault();
      dirty = true;
      el.focus();
      announce(list, el);
    });
    // Tastatur-Aenderungen auch speichern, wenn der Fokus die Liste verlaesst
    // (erst im naechsten Takt pruefen: beim Verschieben verliert das Bild kurz den Fokus und bekommt ihn zurueck)
    list.addEventListener("focusout", function () {
      setTimeout(function () {
        if (dirty && !list.contains(document.activeElement)) save(list);
      }, 0);
    });
  });
})();

// Bild-Editor beim Hochladen: Ausschnitt, Groesse und Drehung im Rahmen des Etiketts festlegen.
// Gerechnet wird in Millimetern des Etiketts; hochgeladen wird genau der sichtbare Ausschnitt als JPEG.
// Ohne passende Browser-Funktionen bleibt der normale Upload (das Bild wird dann eingepasst gedruckt).
(function () {
  var form = document.querySelector("form[data-label]");
  if (!form || !window.createImageBitmap || !window.DataTransfer) return;
  var editor = form.querySelector(".editor");
  var canvas = editor.querySelector("canvas");
  var ctx = canvas.getContext("2d");
  var input = form.querySelector('input[type="file"]');
  var zoomInput = editor.querySelector("[data-zoom]");
  var orientButton = editor.querySelector('[data-act="orient"]');
  var submit = form.querySelector('button:not([type="button"])');
  var dims = form.getAttribute("data-label").split(",").map(Number);  // Breite, Hoehe, Innenabstand (mm)
  var Z_MIN = 0.4, MAX_OUT = 2000, MIN_OUT = 900;
  var bmp = null, name = "";
  var st = {};  // rot (Vierteldrehungen), portrait, z (1 = ganzes Bild sichtbar), ox/oy (mm)
  var pointers = {}, pinch = null, sending = false;

  function label() {  // Etikett aussen und Druckbereich innen, in mm
    var w = dims[0], h = dims[1];
    return st.portrait ? { lw: h, lh: w, fw: h - 2 * dims[2], fh: w - 2 * dims[2] }
                       : { lw: w, lh: h, fw: w - 2 * dims[2], fh: h - 2 * dims[2] };
  }
  function imageSize() {  // Bildmasse nach der Drehung, in Pixeln
    return st.rot % 2 ? { w: bmp.height, h: bmp.width } : { w: bmp.width, h: bmp.height };
  }
  function scales() {  // mm pro Pixel: ganzes Bild sichtbar / Etikett ganz gefuellt
    var L = label(), I = imageSize();
    var contain = Math.min(L.fw / I.w, L.fh / I.h), cover = Math.max(L.fw / I.w, L.fh / I.h);
    return { contain: contain, zFill: cover / contain, zMax: Math.max(4, cover / contain * 4) };
  }
  function clamp() {
    var S = scales(), L = label(), I = imageSize();
    st.z = Math.min(Math.max(st.z, Z_MIN), S.zMax);
    var s = S.contain * st.z;
    // Groesseres Bild deckt den Rahmen immer ab, kleineres bleibt ganz im Rahmen
    var lx = Math.abs(I.w * s - L.fw) / 2, ly = Math.abs(I.h * s - L.fh) / 2;
    st.ox = Math.min(Math.max(st.ox, -lx), lx);
    st.oy = Math.min(Math.max(st.oy, -ly), ly);
  }
  function paint(c, q, offX, offY, L) {  // Bild in den Druckbereich zeichnen, q = Pixel pro mm
    var s = scales().contain * st.z;
    c.save();
    c.translate(offX + (L.fw / 2 + st.ox) * q, offY + (L.fh / 2 + st.oy) * q);
    c.rotate(st.rot * Math.PI / 2);
    c.scale(s * q, s * q);
    c.imageSmoothingQuality = "high";
    c.drawImage(bmp, -bmp.width / 2, -bmp.height / 2);
    c.restore();
  }
  function draw() {
    if (!bmp) return;
    clamp();
    var L = label();
    var avail = editor.clientWidth || 320;
    var cssW = Math.min(avail, 460, 340 * L.lw / L.lh);  // Hochkant nicht hoeher als 340 px
    var cssH = cssW * L.lh / L.lw, dpr = window.devicePixelRatio || 1;
    canvas.style.width = cssW + "px";
    canvas.style.height = cssH + "px";
    canvas.style.borderRadius = (2 * cssW / L.lw) + "px";  // Etikett hat 2 mm Eckenradius
    canvas.width = Math.round(cssW * dpr);
    canvas.height = Math.round(cssH * dpr);
    var q = canvas.width / L.lw, inset = dims[2] * q;
    ctx.fillStyle = "#fff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.beginPath();
    ctx.rect(inset, inset, L.fw * q, L.fh * q);
    ctx.clip();
    paint(ctx, q, inset, inset, L);
    ctx.restore();
    var S = scales();
    zoomInput.value = Math.round(1000 * Math.log(st.z / Z_MIN) / Math.log(S.zMax / Z_MIN));
    orientButton.setAttribute("aria-pressed", String(st.portrait));
  }
  function reset(fill) {
    st.ox = st.oy = 0;
    st.z = fill ? scales().zFill : 1;
    draw();
  }
  function mmPerCssPx() {
    return label().lw / canvas.getBoundingClientRect().width;
  }
  function pan(dxCss, dyCss) {
    var k = mmPerCssPx();
    st.ox += dxCss * k;
    st.oy += dyCss * k;
    draw();
  }
  function zoomBy(f) {
    st.z *= f;
    draw();
  }

  input.addEventListener("change", function () {
    if (bmp && bmp.close) bmp.close();
    bmp = null;
    editor.hidden = true;
    var file = input.files[0];
    if (!file) return;
    name = file.name.replace(/\.[^.]*$/, "") || "bild";
    // Vektor (SVG/PDF) nicht im Browser zu JPEG machen: der Server rastert es gestochen scharf
    if (/svg|pdf/i.test(file.type) || /\.(svg|pdf)$/i.test(file.name)) return;
    createImageBitmap(file, { imageOrientation: "from-image" })
      .catch(function () { return createImageBitmap(file); })  // aeltere Browser kennen die Option nicht
      .then(function (b) {
        bmp = b;
        st = { rot: 0, portrait: b.height > b.width, z: 1, ox: 0, oy: 0 };
        editor.hidden = false;
        draw();
      })
      .catch(function () { editor.hidden = true; });  // Server prueft und meldet ungueltige Dateien
  });

  editor.addEventListener("click", function (e) {
    var act = e.target.closest("[data-act]");
    if (!act || !bmp) return;
    var a = act.getAttribute("data-act");
    if (a === "rotate") st.rot = (st.rot + 1) % 4;
    if (a === "orient") st.portrait = !st.portrait;
    reset(a === "fill");
  });
  zoomInput.addEventListener("input", function () {
    var S = scales();
    st.z = Z_MIN * Math.pow(S.zMax / Z_MIN, zoomInput.value / 1000);
    draw();
  });

  // Verschieben mit Maus oder Finger, Zoomen mit zwei Fingern oder dem Mausrad
  canvas.addEventListener("pointerdown", function (e) {
    pointers[e.pointerId] = { x: e.clientX, y: e.clientY };
    try { canvas.setPointerCapture(e.pointerId); } catch (err) { /* ohne Capture geht es auch */ }
    pinch = null;
  });
  canvas.addEventListener("pointermove", function (e) {
    var p = pointers[e.pointerId];
    if (!p) return;
    var ids = Object.keys(pointers);
    if (ids.length === 1) {
      pan(e.clientX - p.x, e.clientY - p.y);
    } else if (ids.length === 2) {
      p.x = e.clientX;
      p.y = e.clientY;
      var a = pointers[ids[0]], b = pointers[ids[1]];
      var dist = Math.hypot(a.x - b.x, a.y - b.y), mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      if (pinch && pinch.dist > 0) {
        st.z *= dist / pinch.dist;
        pan(mid.x - pinch.mid.x, mid.y - pinch.mid.y);
      }
      pinch = { dist: dist, mid: mid };
      return;
    }
    p.x = e.clientX;
    p.y = e.clientY;
  });
  function lift(e) {
    delete pointers[e.pointerId];
    pinch = null;
  }
  canvas.addEventListener("pointerup", lift);
  canvas.addEventListener("pointercancel", lift);
  canvas.addEventListener("wheel", function (e) {
    e.preventDefault();
    zoomBy(Math.exp(-e.deltaY * 0.0015));
  }, { passive: false });
  canvas.addEventListener("keydown", function (e) {
    var step = e.shiftKey ? 20 : 4;
    var moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
    if (moves[e.key]) pan(moves[e.key][0], moves[e.key][1]);
    else if (e.key === "+" || e.key === "=") zoomBy(1.1);
    else if (e.key === "-") zoomBy(1 / 1.1);
    else return;
    e.preventDefault();
  });
  window.addEventListener("resize", draw);

  // Beim Absenden genau den Druckbereich als JPEG erzeugen und statt des Originals hochladen
  form.addEventListener("submit", function (e) {
    if (!bmp || sending) return;
    e.preventDefault();
    sending = true;
    submit.disabled = true;
    submit.textContent = "Wird vorbereitet …";
    clamp();
    var L = label(), s = scales().contain * st.z;
    // Aufloesung des Ausschnitts im Original, begrenzt auf 900-2000 px an der laengeren Seite
    var native = Math.max(L.fw, L.fh) / s;
    var q = Math.min(MAX_OUT, Math.max(MIN_OUT, native)) / Math.max(L.fw, L.fh);
    var out = document.createElement("canvas");
    out.width = Math.round(L.fw * q);
    out.height = Math.round(L.fh * q);
    var c = out.getContext("2d");
    c.fillStyle = "#fff";
    c.fillRect(0, 0, out.width, out.height);
    paint(c, q, 0, 0, L);
    out.toBlob(function (blob) {
      if (!blob) return form.submit();  // Bild zu gross fuer den Browser: Original hochladen
      try {
        var list = new DataTransfer();
        list.items.add(new File([blob], name + "-sticker.jpg", { type: "image/jpeg" }));
        input.files = list.files;
      } catch (err) {
        // Kein Austausch moeglich: Original hochladen, es wird eingepasst gedruckt
      }
      form.submit();
    }, "image/jpeg", 0.92);
  });
})();
