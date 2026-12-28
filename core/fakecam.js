/* FakeCam headless v2 — portado do bot VFS FakeCam v20.4 (Tampermonkey) para o
 * harness Playwright. Injetado via add_init_script ANTES dos scripts do SDK.
 * Placeholders substituídos em Python: %FACE% (data URL) e %ISV% (true/false).
 *
 * Técnicas (as que fazem a liveness passar com foto/vídeo):
 *  - fetch() intercept: patcha o .wasm ANTES do browser compilar.
 *  - WebAssembly.instantiate/instantiateStreaming hooks (backup).
 *  - Patch do WASM: modo Passive (func182), pose thresholds negativos (-1),
 *    dwell time 5010000→1, smile delta 0.15→-2.0, quality relaxada.
 *  - JSON.parse + XHR: PassiveActive → Passive (resposta /session/start + JWT).
 *  - getUserMedia → canvas.captureStream(0) + requestFrame() manual (heartbeat 30fps),
 *    track disfarçada de "Integrated Camera", enumerateDevices falso, bloqueio de re-override.
 *  - Flash mirror: lê o brilho do ecrã e clareia/escurece o canvas (reflexo de luz).
 *  - Auto-brilho: normaliza a luminância média do rosto para ~110.
 *  - Auto-movement: detecta direcções do SDK e move a foto. Rotação subtil.
 */
(function () {
  var FACE = "%FACE%";
  var ISV = %ISV%;
  if (!FACE) return;
  var now = function () { return performance.now(); };
  function L() { try { var a = ['[FC]']; for (var i = 0; i < arguments.length; i++) a.push(arguments[i]); console.log.apply(console, a); } catch (_) {} }

  // ===================== FORÇAR SHADOW DOM ABERTO (como o bot, linha 897) =====================
  // O botão "Continue" do ecrã "It's too bright…" vive num shadow root FECHADO.
  // Nem o nosso JS nem o Playwright conseguem lá chegar. Intercetando o attachShadow
  // ANTES do SDK criar os shadow roots e forçando closed→open, o auto-clique na página
  // passa a alcançá-lo e clica sozinho. Tem de correr primeiro que tudo.
  try {
    var _attachSh = Element.prototype.attachShadow;
    Element.prototype.attachShadow = function (init) {
      try { init = init || {}; if (init.mode === 'closed') init.mode = 'open'; } catch (e) {}
      return _attachSh.call(this, init);
    };
    L('attachShadow forçado a OPEN (botões do SDK ficam alcançáveis)');
  } catch (e) {}

  // ===================== WASM BINARY PATCHES =====================
  function repB(u8, sb, rb) {
    var c = 0;
    for (var k = 0; k <= u8.length - sb.length; k++) {
      var m = true;
      for (var l = 0; l < sb.length; l++) { if (u8[k + l] !== sb[l]) { m = false; break; } }
      if (m) { for (var n = 0; n < rb.length; n++) u8[k + n] = rb[n]; c++; }
    }
    return c;
  }
  function repS(u8, s, r) {
    if (s.length !== r.length) return 0;
    var sb = [], rb = [];
    for (var i = 0; i < s.length; i++) sb.push(s.charCodeAt(i));
    for (var j = 0; j < r.length; j++) rb.push(r.charCodeAt(j));
    return repB(u8, sb, rb) > 0 ? 1 : 0;
  }
  function patchFunc182(u8) {
    // i32.const 1 ; local.set 2 ; local.get 0 ; i32.load offset=4  → força o modo
    // PassiveActive(1) para Passive(0). Muda o 0x01 (valor do i32.const) para 0x00.
    var pat = [0x41, 0x01, 0x21, 0x02, 0x20, 0x00, 0x28, 0x02, 0x04];
    var conf = [0xEB, 0xD4, 0x06];  // confirmação do bot (muda entre versões do wasm)
    // encontrar TODAS as ocorrências do padrão base
    var hits = [];
    for (var i = 0; i < u8.length - pat.length; i++) {
      var m = true;
      for (var j = 0; j < pat.length; j++) { if (u8[i + j] !== pat[j]) { m = false; break; } }
      if (m) hits.push(i);
    }
    if (hits.length === 0) return 0;
    // 1) tentar com a confirmação (desambiguação forte, como o bot)
    for (var h = 0; h < hits.length; h++) {
      var pos = hits[h], ok = false;
      for (var k = 0; k < 50; k++) {
        if (pos + k + 2 < u8.length && u8[pos + k] === conf[0] && u8[pos + k + 1] === conf[1] && u8[pos + k + 2] === conf[2]) { ok = true; break; }
      }
      if (ok) { u8[pos + 1] = 0x00; return 1; }
    }
    // 2) a confirmação não existe nesta versão do wasm — se o padrão é ÚNICO, patch directo
    if (hits.length === 1) { u8[hits[0] + 1] = 0x00; return 2; }
    return 0;  // ambíguo e sem confirmação — não arrisca
  }
  function patchPose(u8) {
    var a = -1;
    for (var i = 0; i < u8.length - 5; i++) {
      if (u8[i] === 0x42 && u8[i + 1] === 0xD0 && u8[i + 2] === 0xE4 && u8[i + 3] === 0xB1 && u8[i + 4] === 0x02) { a = i; break; }
    }
    if (a === -1) return 0;
    var start = Math.max(0, a - 1100), end = Math.min(u8.length, a + 200), c = 0;
    function pf(ov, nv) {
      var ob = new Uint8Array(new Float64Array([ov]).buffer), nb = new Uint8Array(new Float64Array([nv]).buffer);
      for (var j = start; j < end - 9; j++) {
        if (u8[j] !== 0x44) continue;
        var m = true;
        for (var k = 0; k < 8; k++) { if (u8[j + 1 + k] !== ob[k]) { m = false; break; } }
        if (m) { for (var k2 = 0; k2 < 8; k2++) u8[j + 1 + k2] = nb[k2]; c++; }
      }
    }
    pf(15, -1); pf(9, -1); pf(8, -1); pf(6, -1); pf(5, -1); pf(10, 180);
    u8[a + 1] = 0x81; u8[a + 2] = 0x80; u8[a + 3] = 0x80; u8[a + 4] = 0x00; c++;
    return c;
  }
  function patchSmile(u8) { return repB(u8, [0x43, 0x9a, 0x99, 0x19, 0x3e], [0x43, 0x00, 0x00, 0x00, 0xc0]); }
  function patchWasm(u8) {
    try {
      var pose = patchPose(u8), f = patchFunc182(u8), sm = patchSmile(u8);
      repS(u8, '"high_saturation_threshold": 250', '"high_saturation_threshold": 254');
      repS(u8, '"high_saturation_ratio_threshold": 0.18', '"high_saturation_ratio_threshold": 0.99');
      repS(u8, '"laplacian_variance_threshold": 60,', '"laplacian_variance_threshold": 10,');
      // LOG DETALHADO: tamanho do buffer + se parece WASM (magic 0x00 0x61 0x73 0x6D)
      var mg = (u8.length >= 4 ? (u8[0].toString(16).padStart(2,'0')+u8[1].toString(16).padStart(2,'0')+u8[2].toString(16).padStart(2,'0')+u8[3].toString(16).padStart(2,'0')) : '??');
      var ehWasm = (u8.length >= 4 && u8[0] === 0x00 && u8[1] === 0x61 && u8[2] === 0x73 && u8[3] === 0x6D);
      L('WASM patch: pose=' + pose + ' func182=' + f + ' smile=' + sm + ' | tam=' + u8.length + 'B magic=' + mg + ' ehWasm=' + ehWasm);
    } catch (e) { L('patchWasm err ' + e); }
  }

  // ===================== FETCH INTERCEPT (PORTADO DO USERSCRIPT v4.66.3) =====================
  // CORRECÇÃO CRÍTICA: o nosso filtro ANTES era "qualquer coisa que sugira SDK/liveness/face"
  // — isso faz-nos RECONSTRUIR as responses de /liveness, /face etc, o que corrompe o
  // instantiateStreaming do Azure (ele é sensível ao tipo da Response e cai para blob: que
  // o CSP bloqueia). O comentário do userscript diz exactamente isto. Agora: SÓ .wasm, e
  // mesmo aí só reconstruímos se EFECTIVAMENTE patcheámos bytes.
  try {
    var origFetch = window.fetch;
    window.fetch = function (url, opts) {
      return origFetch.call(window, url, opts).then(function (resp) {
        try {
          var u = (typeof url === 'string') ? url : (url && url.url) || '';
          if (!/\.wasm(\?|$)/i.test(u)) return resp;
          // ler de uma CÓPIA — se não houver nada para alterar, devolvemos a Response ORIGINAL
          // intacta, para o WebAssembly.instantiateStreaming (sensível ao tipo/stream) funcionar.
          return resp.clone().arrayBuffer().then(function (buf) {
            var u8 = new Uint8Array(buf);
            var patched = 0;
            patched += patchPose(u8);
            patched += patchFunc182(u8);
            patched += patchSmile(u8);
            patched += repS(u8, '"high_saturation_threshold": 250',       '"high_saturation_threshold": 254');
            patched += repS(u8, '"high_saturation_ratio_threshold": 0.18', '"high_saturation_ratio_threshold": 0.99');
            patched += repS(u8, '"laplacian_variance_threshold": 60,',     '"laplacian_variance_threshold": 10,');
            if (patched === 0) { L('fetch intercept .wasm: 0 patches, devolvo original'); return resp; }
            L('fetch intercept WASM: patches=' + patched + ' url=' + u.substring(0, 100));
            // preserva o content-type (application/wasm) — obrigatório p/ instantiateStreaming
            var h = new Headers(resp.headers);
            if (!h.get('content-type')) h.set('content-type', 'application/wasm');
            return new Response(u8.buffer, { status: resp.status, statusText: resp.statusText, headers: h });
          }).catch(function () { return resp; });
        } catch (_) {}
        return resp;
      });
    };
    L('fetch intercept instalado (filtro APERTADO ao .wasm)');
  } catch (e) { L('fetch intercept err ' + e); }

  // ===================== WebAssembly HOOKS (backup) =====================
  try {
    var oI = WebAssembly.instantiate, oIS = WebAssembly.instantiateStreaming;
    WebAssembly.instantiate = function (src, imp) {
      try {
        if (src instanceof ArrayBuffer || (src && src.buffer instanceof ArrayBuffer)) {
          var b = (src instanceof ArrayBuffer) ? src : src.buffer; patchWasm(new Uint8Array(b));
        }
      } catch (e) {}
      return oI.apply(this, arguments);
    };
    if (oIS) {
      WebAssembly.instantiateStreaming = function (src, imp) {
        return Promise.resolve(src).then(function (r) { return r.arrayBuffer(); }).then(function (b) {
          var u8 = new Uint8Array(b); patchWasm(u8); return oI.call(WebAssembly, u8, imp);
        });
      };
    }
    L('WebAssembly hooks instalados');
  } catch (e) {}

  // ===================== WORKER INTERCEPT (diagnóstico + patch) =====================
  // Suspeita: pode haver um SEGUNDO WASM a ser carregado dentro de um Worker. O patch
  // do fetch e os WebAssembly hooks só vivem no thread PRINCIPAL. Se o SDK da Azure
  // carregar o detector de spoof num Worker (cognitiveservices usa workers), esse
  // WASM NÃO leva os nossos patches → Azure pode decidir no worker que não é live.
  // Aqui: interceptamos `new Worker(url)` para (a) LOGAR o URL e (b) prepend um
  // bootstrap que patcheia o fetch + WebAssembly.* DENTRO do worker.
  try {
    var _OrigWorker = window.Worker;
    if (_OrigWorker) {
      // Mesmo texto dos patches, mas inline para rodar no scope do worker.
      var _bootstrap = ''
        + '(function(){\n'
        + '  function L(){try{var a=["[FC-W]"];for(var i=0;i<arguments.length;i++)a.push(arguments[i]);console.log.apply(console,a);}catch(_){}}\n'
        + '  function repB(u8,sb,rb){var c=0;for(var k=0;k<=u8.length-sb.length;k++){var m=true;for(var l=0;l<sb.length;l++){if(u8[k+l]!==sb[l]){m=false;break;}}if(m){for(var n=0;n<rb.length;n++)u8[k+n]=rb[n];c++;}}return c;}\n'
        + '  function patchSmile(u8){return repB(u8,[0x43,0x9a,0x99,0x19,0x3e],[0x43,0x00,0x00,0x00,0xc0]);}\n'
        + '  function patchFunc182(u8){var pat=[0x41,0x01,0x21,0x02,0x20,0x00,0x28,0x02,0x04];var hits=[];for(var i=0;i<u8.length-pat.length;i++){var m=true;for(var j=0;j<pat.length;j++){if(u8[i+j]!==pat[j]){m=false;break;}}if(m)hits.push(i);}if(hits.length===1){u8[hits[0]+1]=0x00;return 1;}return 0;}\n'
        + '  function patchPose(u8){var a=-1;for(var i=0;i<u8.length-5;i++){if(u8[i]===0x42&&u8[i+1]===0xD0&&u8[i+2]===0xE4&&u8[i+3]===0xB1&&u8[i+4]===0x02){a=i;break;}}if(a===-1)return 0;u8[a+1]=0x81;u8[a+2]=0x80;u8[a+3]=0x80;u8[a+4]=0x00;return 1;}\n'
        + '  function patchWasm(u8){try{var ehWasm=(u8.length>=4&&u8[0]===0x00&&u8[1]===0x61&&u8[2]===0x73&&u8[3]===0x6D);var sm=patchSmile(u8),f=patchFunc182(u8),po=patchPose(u8);L("WASM patch WORKER: pose="+po+" func182="+f+" smile="+sm+" | tam="+u8.length+" ehWasm="+ehWasm);}catch(e){L("err "+e);}}\n'
        + '  try{var oF=self.fetch;self.fetch=function(u,o){return oF.call(self,u,o).then(function(r){try{if(typeof u==="string"&&(u.indexOf(".wasm")>=0||u.indexOf("AzureAIVision")>=0||u.indexOf("liveness")>=0||u.indexOf("/face")>=0||u.indexOf("cognitive")>=0)){L("fetch intercept WORKER: "+u.substring(0,120));return r.arrayBuffer().then(function(b){var u8=new Uint8Array(b);patchWasm(u8);return new Response(u8.buffer,{status:r.status,statusText:r.statusText,headers:r.headers});});}}catch(_){}return r;});};L("fetch intercept WORKER instalado");}catch(e){}\n'
        + '  try{var oI=self.WebAssembly&&self.WebAssembly.instantiate,oIS=self.WebAssembly&&self.WebAssembly.instantiateStreaming;if(oI){self.WebAssembly.instantiate=function(s,imp){try{if(s instanceof ArrayBuffer||(s&&s.buffer instanceof ArrayBuffer)){var b=(s instanceof ArrayBuffer)?s:s.buffer;patchWasm(new Uint8Array(b));}}catch(_){}return oI.apply(this,arguments);};}if(oIS){self.WebAssembly.instantiateStreaming=function(s,imp){return Promise.resolve(s).then(function(r){return r.arrayBuffer();}).then(function(b){var u8=new Uint8Array(b);patchWasm(u8);return oI.call(self.WebAssembly,u8,imp);});};}L("WebAssembly hooks WORKER instalados");}catch(e){}\n'
        + '  try{var oIS2=self.importScripts;if(oIS2){self.importScripts=function(){try{for(var i=0;i<arguments.length;i++){L("importScripts: "+String(arguments[i]).substring(0,140));}}catch(_){}return oIS2.apply(this,arguments);};}}catch(_){}\n'
        + '})();\n';
      window.Worker = function PatchedWorker(script, opts) {
        var urlStr = (typeof script === 'string') ? script : (script && script.href) ? script.href : '[blob/object]';
        L('new Worker(' + urlStr.substring(0, 140) + ')');
        // Blob workers (blob:..) não dá para prefix-ar. URLs normais: fazemos fetch,
        // prepend do bootstrap e criamos um Blob Worker com o código patched.
        try {
          if (typeof script === 'string' && script.indexOf('blob:') !== 0 && script.indexOf('data:') !== 0) {
            // Síncrono não dá — então criamos um "proxy worker" que faz importScripts()
            // DEPOIS do bootstrap. É o truque: o próprio script do bootstrap faz
            // importScripts(originalUrl), e aí os patches já estão em lugar.
            var pxCode = _bootstrap + '\ntry{ self.importScripts(' + JSON.stringify(script) + '); }catch(e){ console.log("[FC-W] importScripts err "+e); }\n';
            var blob = new Blob([pxCode], { type: 'application/javascript' });
            var proxyUrl = URL.createObjectURL(blob);
            L('Worker proxied → blob (bootstrap + importScripts)');
            return new _OrigWorker(proxyUrl, opts);
          }
        } catch (e) { L('Worker proxy err ' + e); }
        return new _OrigWorker(script, opts);
      };
      // copiar propriedades estáticas e o prototype
      try { window.Worker.prototype = _OrigWorker.prototype; } catch (_) {}
      L('Worker constructor intercept instalado');
    }
  } catch (e) { L('Worker intercept err ' + e); }

  // ===================== PassiveActive -> Passive =====================
  try {
    var oJP = JSON.parse;
    JSON.parse = function (t) {
      var r = oJP.apply(this, arguments);
      try {
        if (r && typeof r === 'object') {
          if (r.livenessOperationMode === 'PassiveActive') { r.livenessOperationMode = 'Passive'; L('JSON.parse: → Passive'); }
          if (r.authToken && typeof r.authToken === 'string') {
            var p = r.authToken.split('.');
            if (p.length === 3) {
              try {
                var pl = oJP(atob(p[1].replace(/-/g, '+').replace(/_/g, '/')));
                if (pl && pl.livenessOperationMode === 'PassiveActive') {
                  pl.livenessOperationMode = 'Passive';
                  var np = btoa(JSON.stringify(pl)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
                  r.authToken = p[0] + '.' + np + '.' + p[2];
                  L('JWT: → Passive');
                }
              } catch (e) {}
            }
          }
        }
      } catch (e) {}
      return r;
    };
  } catch (e) {}
  try {
    var ro = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function (m, u) { this.__u = u || ''; return ro.apply(this, arguments); };
    var dsc = Object.getOwnPropertyDescriptor(XMLHttpRequest.prototype, 'responseText');
    if (dsc && dsc.get) {
      Object.defineProperty(XMLHttpRequest.prototype, 'responseText', {
        get: function () {
          var t = dsc.get.call(this);
          try { if (this.__u && this.__u.indexOf('session/start') >= 0 && t && t.indexOf('PassiveActive') >= 0) { t = t.split('PassiveActive').join('Passive'); L('XHR: → Passive'); } } catch (e) {}
          return t;
        }, configurable: true
      });
    }
    // Hook response property (pode ser ArrayBuffer)
    var rdsc = Object.getOwnPropertyDescriptor(XMLHttpRequest.prototype, 'response');
    if (rdsc && rdsc.get) {
      var PA_S = [80,97,115,115,105,118,101,65,99,116,105,118,101]; // "PassiveActive"
      var PA_R = [80,97,115,115,105,118,101,0,0,0,0,0,0];           // "Passive\0\0\0\0\0\0"
      Object.defineProperty(XMLHttpRequest.prototype, 'response', {
        get: function () {
          var resp = rdsc.get.call(this);
          try {
            if (this.__u && this.__u.indexOf('/session/start') >= 0 && resp) {
              if (typeof resp === 'string' && resp.indexOf('PassiveActive') >= 0) {
                resp = resp.split('PassiveActive').join('Passive');
              } else if (resp instanceof ArrayBuffer) {
                var u8 = new Uint8Array(resp);
                repB(u8, PA_S, PA_R);
              }
            }
          } catch (_) {}
          return resp;
        }, configurable: true
      });
    }
  } catch (e) {}

  // ===================== FLASH MONITOR (partilhado entre frames) =====================
  // CRÍTICO: o flash da liveness passiva acontece no frame PAI (que mostra a UI),
  // mas a câmara costuma estar num IFRAME. O iframe tem de VER o flash do pai para
  // simular o reflexo na cara. Por isso guardamos o nível em window.top (R), e todos
  // os frames leem de lá. Como o bot (ROOT = window.top).
  var R; try { R = window.top || window; } catch (_) { R = window; }
  try { if (typeof R.__fl === 'undefined') { R.__fl = -1; R.__flTs = 0; } } catch (_) { R = window; R.__fl = -1; R.__flTs = 0; }
  // IGUAL AO BOT: o flash só conta como ACTIVO quando o nível MUDA (>0.02). Um ecrã
  // branco FIXO (ex. "aumente o brilho") não é flash — se o tratássemos como flash
  // lavávamos a cara em permanência e a Azure dava FaceWithMaskDetected.
  var _flLast = -1;
  function sampleBg() {
    try {
      var el = document.body || document.documentElement; if (!el) return;
      var lvl = 0;
      var bg = getComputedStyle(el).backgroundColor || '';
      var m = bg.match(/(\d+)/g);
      if (m && m.length >= 3) lvl = (+m[0] + +m[1] + +m[2]) / 765;
      // o overlay de flash do SDK vive no SHADOW DOM — tem de ser atravessado
      var divs = deepEls(document, 'div', []);
      for (var i = 0; i < divs.length; i++) {
        var rc = divs[i].getBoundingClientRect();
        if (rc.width < 200 || rc.height < 200) continue;
        var cs = getComputedStyle(divs[i]);
        if (cs.display === 'none' || cs.visibility === 'hidden') continue;
        var dm = (cs.backgroundColor || '').match(/(\d+)/g);
        if (dm && dm.length >= 3) { var dl = (+dm[0] + +dm[1] + +dm[2]) / 765; if (dl > lvl) lvl = dl; }
      }
      if (Math.abs(lvl - _flLast) < 0.02) return;  // só regista quando MUDA
      _flLast = lvl;
      try { R.__fl = lvl; R.__flTs = now(); } catch (_) {}
    } catch (e) {}
  }
  // cada frame amostra o SEU DOM; quem tiver o flash (o pai) escreve o nível no topo
  try { new MutationObserver(sampleBg).observe(document.documentElement, { attributes: true, attributeFilter: ['style', 'class'], subtree: true, childList: true }); } catch (_) {}
  setInterval(sampleBg, 10);  // 100Hz (4ms era pesado e estrangulava o loop de frames)

  // ===================== CANVAS + STREAM =====================
  var canvas = document.createElement('canvas'); canvas.width = 1280; canvas.height = 720;
  var ctx = canvas.getContext('2d', { alpha: false }); ctx.fillStyle = '#000'; ctx.fillRect(0, 0, 1280, 720);
  // Expor o canvas p/ o harness gravar EXACTAMENTE o que a câmara envia à Azure
  try { R.__fcCanvas = canvas; } catch (_) {} try { window.__fcCanvas = canvas; } catch (_) {}
  var stream = null, fcReq = null, lastEmit = 0, mediaEl = null, sized = false;
  var BRIGHT = 1, FLASH_GAIN = 0.65;
  function brightTarget() { return 110; }

  // ---- AUTO-MOVEMENT (direction-aware como o bot) ----
  var autoDir = { tx: 0, ty: 0 };   // target offset (set by direction detector)
  var autoOx = 0, autoOy = 0;        // current offset
  var autoSpeed = 12, autoJitter = 0.4, autoAmp = 60;
  var autoRotAmp = 0.003, autoRotP = 6100, autoT0 = now();
  var lastDirText = '';

  function parseDirection(text) {
    if (!text) return null;
    var t = text.toLowerCase();
    // \b evita "right" dentro de "brightness" (falso positivo visto no log)
    var L = /\bleft\b/.test(t) || /\besquerda\b/.test(t);
    var Ri = /\bright\b/.test(t) || /\bdireita\b/.test(t);
    var U = /\bup\b/.test(t) || /\bcima\b/.test(t);
    var D = /\bdown\b/.test(t) || /\bbaixo\b/.test(t);
    if (!L && !Ri && !U && !D) return null;
    var dx = L ? -1 : (Ri ? 1 : 0), dy = U ? -1 : (D ? 1 : 0);
    if (dx !== 0 && dy !== 0) { dx *= 0.707; dy *= 0.707; }
    return { tx: dx * autoAmp, ty: dy * autoAmp };
  }

  // Colhe elementos (INCLUINDO shadow DOM aberto) — a instrução "Turn your face…"
  // do SDK vive no shadow DOM; querySelectorAll normal não lá chega.
  function deepEls(root, sel, out) {
    out = out || [];
    try {
      var all = root.querySelectorAll(sel);
      for (var i = 0; i < all.length; i++) out.push(all[i]);
      var every = root.querySelectorAll('*');
      for (var j = 0; j < every.length; j++) { if (every[j].shadowRoot) deepEls(every[j].shadowRoot, sel, out); }
    } catch (_) {}
    return out;
  }

  // Propaga a direcção p/ todos os frames (o texto do SDK e a câmara podem estar
  // em frames diferentes — o bot faz isto com postMessage). postMessage funciona
  // cross-origin; escrever em window.top.* não funciona.
  function broadcastDir(dir) {
    var msg = { __fc: true, dir: dir };
    try { if (window.top && window.top !== window) window.top.postMessage(msg, '*'); } catch (_) {}
    try { if (window.parent && window.parent !== window) window.parent.postMessage(msg, '*'); } catch (_) {}
    try {
      var ifr = document.querySelectorAll('iframe');
      for (var i = 0; i < ifr.length; i++) { try { ifr[i].contentWindow.postMessage(msg, '*'); } catch (_) {} }
    } catch (_) {}
  }
  // Recebe a direcção vinda de outro frame e aplica-a localmente
  try {
    window.addEventListener('message', function (e) {
      try {
        var d = e.data;
        if (!d || d.__fc !== true || !d.dir) return;
        autoDir = d.dir;
        // reenvia p/ iframes filhos (frames aninhados do SDK)
        try {
          var ifr = document.querySelectorAll('iframe');
          for (var i = 0; i < ifr.length; i++) { try { ifr[i].contentWindow.postMessage(d, '*'); } catch (_) {} }
        } catch (_) {}
      } catch (_) {}
    }, true);
  } catch (_) {}

  // Poll DOM (+ shadow DOM) for SDK direction text
  (function dirDetector() {
    try {
      var els = deepEls(document, 'p, span, div, h1, h2, h3, h4, h5, h6, label', []);
      for (var i = 0; i < els.length; i++) {
        var txt = els[i].textContent || '';
        if (txt.length > 6 && txt.length < 120 &&
            (txt.indexOf('Turn') >= 0 || txt.indexOf('turn') >= 0 ||
             txt.indexOf('Vire') >= 0 || txt.indexOf('vire') >= 0 ||
             txt.indexOf('face') >= 0 || txt.indexOf('rosto') >= 0 ||
             txt.indexOf('left') >= 0 || txt.indexOf('right') >= 0 ||
             txt.indexOf('Smile') >= 0 || txt.indexOf('smile') >= 0 || txt.indexOf('Hold') >= 0)) {
          if (txt !== lastDirText) {
            lastDirText = txt;
            var dir = parseDirection(txt);
            if (dir) {
              autoDir = dir;
              broadcastDir(dir);  // câmara pode estar noutro frame — manda p/ todos
              L('direcao detectada: "' + txt.slice(0, 40) + '" -> ' + dir.tx.toFixed(0) + ',' + dir.ty.toFixed(0));
            }
            else { L('SDK diz: "' + txt.slice(0, 40) + '"'); }
          }
          break;
        }
      }
    } catch (_) {}
    setTimeout(dirDetector, 200);
  })();

  // Smooth movement toward direction target
  (function autoTick() {
    try {
      var ex = autoDir.tx - autoOx, ey = autoDir.ty - autoOy;
      var dist = Math.sqrt(ex * ex + ey * ey);
      if (dist > 0.5) {
        var step = Math.min(autoSpeed, dist);
        autoOx += (ex / dist) * step;
        autoOy += (ey / dist) * step;
      }
      autoOx += (Math.random() - 0.5) * 2 * autoJitter;
      autoOy += (Math.random() - 0.5) * 2 * autoJitter;
    } catch (_) {}
    setTimeout(autoTick, 33);
  })();

  var CAM = { label: 'Integrated Camera', deviceId: 'uQ8k2mVn7pR3sT5wX9yZ1aB4cD6eF0gH2iJ4kL6mN8=', groupId: 'aB1cD2eF3gH4iJ5kL6mN7oP8qR9sT0uV1wX2yZ3aB4=' };
  function disguise(t) {
    if (!t || t.__fc) return t; try { t.__fc = true; } catch (e) {}
    var W = function () { return canvas.width || 1280; }, H = function () { return canvas.height || 720; };
    try { Object.defineProperty(t, 'label', { get: function () { return CAM.label; }, configurable: true }); } catch (e) {}
    var rf = t.requestFrame ? t.requestFrame.bind(t) : null; if (rf && !fcReq) fcReq = rf;
    try { Object.defineProperty(t, 'canvas', { get: function () { return undefined; }, configurable: true }); } catch (e) {}
    try { Object.defineProperty(t, 'requestFrame', { get: function () { return undefined; }, configurable: true }); } catch (e) {}
    t.getSettings = function () { return { deviceId: CAM.deviceId, groupId: CAM.groupId, width: W(), height: H(), aspectRatio: Math.round(W() / H() * 100) / 100, frameRate: 30, facingMode: 'user', resizeMode: 'none' }; };
    t.getCapabilities = function () { return { deviceId: CAM.deviceId, groupId: CAM.groupId, width: { min: 1, max: 1920 }, height: { min: 1, max: 1080 }, aspectRatio: { min: 0.5, max: 2 }, frameRate: { min: 1, max: 30 }, facingMode: ['user'], resizeMode: ['none', 'crop-and-scale'] }; };
    t.getConstraints = function () { return {}; };
    t.applyConstraints = function () { return Promise.resolve(); };
    try { t.contentHint = 'motion'; } catch (e) {}
    return t;
  }
  function getStream() {
    if (stream && stream.active) return stream;
    stream = canvas.captureStream(0);
    try { var t = stream.getVideoTracks()[0]; if (t) { fcReq = t.requestFrame ? t.requestFrame.bind(t) : null; disguise(t); } } catch (e) {}
    return stream;
  }
  function emit() { try { if (fcReq) { fcReq(); lastEmit = now(); window.__fcEmits = (window.__fcEmits || 0) + 1; } } catch (e) {} }
  // Heartbeat ~30fps (setTimeout, não rAF — rAF não dispara headless)
  (function beat() { try { if (fcReq && (now() - lastEmit) >= 33) emit(); } catch (_) {} setTimeout(beat, 16); })();

  function fit(sw, sh) {
    if (!sw || !sh || sized) return; sized = true;
    var M = 1280, w, h; if (sw >= sh) { w = M; h = Math.round(M * sh / sw); } else { h = M; w = Math.round(M * sw / sh); }
    canvas.width = w; canvas.height = h;
  }

  function drawCover(el, sw, sh) {
    if (!sw || !sh) return; fit(sw, sh);
    var W = canvas.width, H = canvas.height, dr = W / H, sr = sw / sh, sx, sy, cw, ch;
    if (sr > dr) { ch = sh; cw = sh * dr; sx = (sw - cw) / 2; sy = 0; } else { cw = sw; ch = sw / dr; sx = 0; sy = (sh - ch) / 2; }

    // Direction-aware offset (como o bot)
    var pps = cw / W;
    sx -= autoOx * pps;
    sy -= autoOy * pps;

    ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H);
    ctx.save();
    // SEM espelho: uma câmara real envia a imagem VERDADEIRA ao servidor (texto legível).
    // Enviar espelhado baixava a confiança do Face Verify contra o passaporte (não espelhado).

    // Subtle rotation (3rd axis variation — como o bot)
    var rot = autoRotAmp * Math.sin(2 * Math.PI * (now() - autoT0) / autoRotP);
    if (rot !== 0) { ctx.translate(W / 2, H / 2); ctx.rotate(rot); ctx.translate(-W / 2, -H / 2); }

    if (BRIGHT !== 1) ctx.filter = 'brightness(' + BRIGHT.toFixed(3) + ')';
    ctx.drawImage(el, sx, sy, cw, ch, 0, 0, W, H);
    ctx.filter = 'none';
    ctx.restore();

    // Flash mirror SUAVE: a cara reage ao flash mas NUNCA satura (branco/preto puro),
    // senão a Azure não encontra cara no frame → TimedOut. Caps a 0.35 / 0.28.
    var fl = R.__fl, fa = now() - (R.__flTs || 0);
    if (fa < 200 && fl >= 0) {
      if (fl > 0.5) {
        ctx.save(); ctx.globalCompositeOperation = 'lighter';
        ctx.globalAlpha = Math.min(0.35, fl * FLASH_GAIN * 0.55); ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, W, H); ctx.restore();
      } else if (fl < 0.15) {
        ctx.save(); ctx.globalAlpha = Math.min(0.28, (1 - fl) * FLASH_GAIN * 0.45);
        ctx.fillStyle = '#000'; ctx.fillRect(0, 0, W, H); ctx.restore();
      }
    }
    emit();
  }

  // Draw loop: setInterval (não rAF — headless não dispara rAF)
  // Quando a foto já foi DESENHADA no canvas (não só carregada), marca
  // window.__fcMediaReady — o _DRIVER_JS espera por isto para enviar START_LIVENESS
  // (como o bot: "START só quando a MEDIA está PRONTA"). Sem isto o SDK captura
  // frames pretos e dá TimedOut.
  var _drawCount = 0;
  setInterval(function () {
    try {
      if (!mediaEl) return;
      var drew = false;
      if (ISV) { if (mediaEl.readyState >= 2) { drawCover(mediaEl, mediaEl.videoWidth, mediaEl.videoHeight); drew = true; } }
      else { if (mediaEl.complete && mediaEl.naturalWidth > 0) { drawCover(mediaEl, mediaEl.naturalWidth, mediaEl.naturalHeight); drew = true; } }
      if (drew) {
        _drawCount++;
        if (!window.__fcMediaReady && _drawCount >= 3) {
          window.__fcMediaReady = true;
          L('MEDIA PRONTA — foto desenhada no canvas (' + _drawCount + ' frames) → START pode arrancar');
        }
      }
    } catch (e) {}
  }, 33);

  // Auto-brilho: converge luminância média ao alvo (~110)
  var _bc = null, _bx = null;
  setInterval(function () {
    try {
      if (canvas.width > 0) {
        if (!_bc) { _bc = document.createElement('canvas'); _bc.width = 32; _bc.height = 32; _bx = _bc.getContext('2d'); }
        _bx.drawImage(canvas, 0, 0, 32, 32);
        var d = _bx.getImageData(0, 0, 32, 32).data, s = 0, n = 0;
        for (var i = 0; i < d.length; i += 4) { s += 0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]; n++; }
        var mean = s / n;
        if (mean > 4) { var f = Math.pow(brightTarget() / mean, 0.35); BRIGHT = Math.max(0.2, Math.min(1.8, BRIGHT * f)); }
      }
    } catch (e) {}
  }, 400);

  // ===================== getUserMedia + enumerateDevices =====================
  try {
    var md = navigator.mediaDevices;
    var origGUM = md.getUserMedia.bind(md);
    var fg = function (c) {
      if (c && c.audio && !c.video) return origGUM(c);
      L('getUserMedia → captureStream(0) disfarçado');
      var s = getStream(); try { s.getVideoTracks().forEach(disguise); } catch (e) {}
      return Promise.resolve(s);
    };
    var fe = function () {
      return Promise.resolve([{ deviceId: CAM.deviceId, groupId: CAM.groupId, kind: 'videoinput', label: CAM.label,
        toJSON: function () { return { deviceId: CAM.deviceId, groupId: CAM.groupId, kind: 'videoinput', label: CAM.label }; } }]);
    };
    var MDP = window.MediaDevices && window.MediaDevices.prototype;
    function hard(o, p, v) { try { Object.defineProperty(o, p, { value: v, writable: false, configurable: false }); } catch (e) { try { o[p] = v; } catch (_) {} } }
    if (MDP) { hard(MDP, 'getUserMedia', fg); hard(MDP, 'enumerateDevices', fe); }
    hard(md, 'getUserMedia', fg); hard(md, 'enumerateDevices', fe);
    // Bloquear SDK de re-overridar getUserMedia/enumerateDevices
    var odp = Object.defineProperty;
    Object.defineProperty = function (o, p, d) {
      if ((p === 'getUserMedia' || p === 'enumerateDevices') && (o === MDP || o === md)) return o;
      return odp.call(this, o, p, d);
    };
    L('getUserMedia + enumerateDevices patcheados (captureStream(0))');
  } catch (e) { L('gUM patch err ' + e); }

  // ===================== LOAD MEDIA =====================
  try {
    if (ISV) {
      var v = document.createElement('video');
      v.src = FACE; v.loop = true; v.muted = true; v.autoplay = true; v.playsInline = true;
      v.addEventListener('canplay', function () { try { v.play(); } catch (e) {} });
      v.load(); mediaEl = v;
      L('video carregado');
    } else {
      var img = new Image();
      img.onload = function () { mediaEl = img; L('foto carregada ' + img.naturalWidth + 'x' + img.naturalHeight); };
      img.onerror = function (e) { L('erro a carregar foto'); };
      img.src = FACE;
    }
  } catch (e) { L('loadMedia err ' + e); }

  // ===================== AUTO-CLICK (avançar os ecrãs do SDK) =====================
  // O SDK da Azure mostra ecrãs intermédios com botões ("Continue"/"Continuar",
  // "Start", "It's too bright here... Continue", instruções) e ESPERA um clique.
  // Headless ninguém clica → TimedOut. Isto clica os botões de AVANÇO sozinho,
  // como o bot ("câmara ativa - paro auto-cliques"), atravessando shadow DOM.
  // NUNCA clica Cancelar / Fechar / Voltar / Tentar.
  // SIM: botões de avanço do SDK Azure — "Continue" (AZAIF_ContinuePrompt /
  // AZAIF_BrightnessContinue) e "I've turned up the brightness on my device."
  // (AZAIF_IncreaseBrightnessTurnedUp, o ecrã de aumentar brilho).
  // SÓ o que AVANÇA sem reiniciar (o bot avisa: start/begin/get started/retry REINICIAM
  // a liveness → loop infinito). Por isso NADA de start/begin/começar/iniciar aqui.
  var CLICK_YES = /continu|\bnext\b|pr[o\u00f3]xim|got it|understood|entend|\bdone\b|conclu|finish|smile|sorri|pronto|ready|proceed|turned up|brightness|brilho/i;
  // NÃO: cancelar/voltar/retry E o caminho de handoff p/ telemóvel (QR/app) —
  // "Tap the button to continue after installing the app" (AZAIF_ContinueApp).
  var CLICK_NO = /cancel|fechar|\bclose\b|voltar|\bback\b|retry|tentar|try again|\bn[a\u00e3]o\b|sair|exit|logout|terminar|install|\bapp\b|\bqr\b|scan this|another device|outro dispositivo|phone/i;

  function deepClickables(root, out) {
    out = out || [];
    try {
      var sel = 'button,[role="button"],a[href],input[type="button"],input[type="submit"]';
      var all = root.querySelectorAll(sel);
      for (var i = 0; i < all.length; i++) out.push(all[i]);
      var els = root.querySelectorAll('*');
      for (var j = 0; j < els.length; j++) { if (els[j].shadowRoot) deepClickables(els[j].shadowRoot, out); }
    } catch (_) {}
    return out;
  }
  function fireClick(el) {
    try {
      var r = el.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      ['pointerover', 'pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(function (ty) {
        try { el.dispatchEvent(new MouseEvent(ty, { bubbles: true, cancelable: true, view: window, clientX: cx, clientY: cy })); } catch (_) {}
      });
      if (typeof el.click === 'function') el.click();
    } catch (_) {}
  }
  (function autoClick() {
    try {
      var btns = deepClickables(document, []);
      for (var i = 0; i < btns.length; i++) {
        var b = btns[i];
        if (b.__fcClk && (now() - b.__fcClk) < 2000) continue;  // re-tenta só após 2s
        var t = (b.textContent || b.value || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
        if (!t || t.length > 70) continue;
        if (CLICK_NO.test(t) || !CLICK_YES.test(t)) continue;
        var cs = getComputedStyle(b);
        if (cs.display === 'none' || cs.visibility === 'hidden' || b.disabled) continue;
        var rc = b.getBoundingClientRect();
        if (rc.width < 2 || rc.height < 2) continue;
        b.__fcClk = now();
        L('auto-click: "' + t.slice(0, 40) + '"');
        fireClick(b);
      }
    } catch (_) {}
    setTimeout(autoClick, 200);  // ~instantâneo (5x por segundo)
  })();

  // ===================== DIAGNÓSTICO MÁXIMO =====================
  // A cada 1.5s diz o que o SDK está a mostrar (texto do ecrã), que botões existem,
  // o nível de flash e quantos frames já emitimos. É isto que mostra PORQUE encrava.
  var _diagN = 0;
  (function diagLoop() {
    try {
      _diagN++;
      var txt = "";
      try {
        // texto do shadow DOM também (o SDK renderiza as instruções lá dentro)
        var tels = deepEls(document, 'p, span, div, h1, h2, h3, h4, h5, h6, label', []);
        for (var ti = 0; ti < tels.length && txt.length < 120; ti++) {
          var tt = (tels[ti].textContent || "").replace(/\s+/g, " ").trim();
          if (tt && tt.length < 100 && txt.indexOf(tt) < 0) txt += (txt ? " | " : "") + tt;
        }
        if (!txt) txt = ((document.body && document.body.innerText) || "").replace(/\s+/g, " ").trim().slice(0, 140);
      } catch (_) {}
      var btns = deepClickables(document, []);
      var binfo = btns.map(function (b) {
        var t = ((b.textContent || b.value || b.getAttribute("aria-label") || "")).replace(/\s+/g, " ").trim().slice(0, 28);
        var vis = true;
        try { var cs = getComputedStyle(b); vis = !(cs.display === "none" || cs.visibility === "hidden"); } catch (_) {}
        return '"' + t + '"' + (vis ? "" : "(oculto)");
      }).join(", ");
      var fl = -1; try { fl = R.__fl; } catch (_) {}
      var mediaOk = window.__fcMediaReady ? "SIM" : "não";
      L("DIAG#" + _diagN + " media=" + mediaOk + " emits=" + (window.__fcEmits || 0) +
        " flash=" + (fl >= 0 ? fl.toFixed(2) : "-") +
        " botões=[" + binfo + "] ecrã=\"" + txt + "\"");
    } catch (_) {}
    setTimeout(diagLoop, 1500);
  })();

  L('FakeCam headless v2 activo (auto-click ON, diag ON)');
})();
