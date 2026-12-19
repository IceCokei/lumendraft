/* LumenDraft · Final Draft Workspace front-end (engine switch edition) */
(function () {
  'use strict';

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  var LS = {
    settings: 'docq.settings.v1',
    formats: 'docq.formats.v1',
    bg: 'docq.bg.v1',
    theme: 'docq.theme.v1',
    engine: 'docq.engine.v1'
  };

  var SAMPLE = '敦煌莫高窟位于甘肃敦煌鸣沙山东麓，开凿于十六国时期，历经十个朝代，形成南北长一千六百多米的洞窟群。现存洞窟七百三十五个，壁画四万五千平方米，彩塑两千余身。莫高窟以壁画和彩塑闻名，被誉为「沙漠中的美术馆」。\n\n第220窟是初唐时期的代表洞窟，壁画色彩仍然鲜艳，人物姿态生动。藏经洞于1900年被发现，出土文献五万余件，涉及宗教、历史、地理、语言等多种学科。\n\n近年来，数字敦煌项目利用高精度摄影与三维重建技术，为洞窟建立数字档案。游客可以通过线上平台近距离观看壁画细节，这也减少了实地参观对壁画的压力。';

  var config = null;
  var settings = readJSON(LS.settings, {});
  var selectedFormats = readJSON(LS.formats, []);
  if (!Array.isArray(selectedFormats)) selectedFormats = [];
  var bg = normBg(readJSON(LS.bg, {}));
  var bgDraft = null;
  var backgrounds = [];
  var uploading = false;
  var theme = 'dark';
  var themeMode = 'auto';
  var themeLockedByQuery = false;
  var queueFilter = 'all';
  var state = { jobs: [], counts: {}, output_root: '' };

  // engine preference: 'llm' | 'local' | null (not decided yet)
  var enginePref = (function () {
    try { return localStorage.getItem(LS.engine); } catch (e) { return null; }
  })();
  if (enginePref !== 'llm' && enginePref !== 'local') enginePref = null;
  var llmState = 'none';   // none | checking | ok | error
  var llmInfo = null;      // {model, latency_ms, error}

  var fetchBusy = false;
  var submitting = false;
  var el = {};

  /* ---------------- utilities ---------------- */
  function readJSON(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      if (!raw) return fallback;
      var v = JSON.parse(raw);
      return v === null || v === undefined ? fallback : v;
    } catch (e) { return fallback; }
  }
  function writeJSON(key, val) { try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {} }
  function writeStr(key, val) { try { localStorage.setItem(key, val); } catch (e) {} }
  function pad2(n) { return n < 10 ? '0' + n : '' + n; }
  function esc(s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function fmtSize(b) {
    b = Number(b) || 0;
    if (b < 1024) return b + ' B';
    if (b < 1024 * 1024) return (b / 1024).toFixed(1) + ' KB';
    return (b / 1024 / 1024).toFixed(2) + ' MB';
  }
  function fmtTime(ts) {
    if (!ts) return '';
    try {
      var d = new Date(ts * 1000), now = new Date();
      var hm = pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
      return d.toDateString() === now.toDateString() ? hm : ((d.getMonth() + 1) + '/' + d.getDate() + ' ' + hm);
    } catch (e) { return ''; }
  }
  function toast(msg, type, ms) {
    var b = el.toastBucket;
    if (!b) return;
    var t = document.createElement('div');
    t.className = 'toast ' + (type || '');
    t.textContent = msg;
    b.appendChild(t);
    setTimeout(function () {
      t.classList.add('out');
      setTimeout(function () { if (t.parentNode) t.parentNode.removeChild(t); }, 260);
    }, ms || 3200);
  }
  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || 'GET', headers: {} };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = (typeof opts.body === 'string') ? opts.body : JSON.stringify(opts.body);
    }
    return fetch(path, init).then(function (res) {
      return res.text().then(function (txt) {
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch (e) {}
        if (!res.ok || (data && data.ok === false)) {
          var err = new Error((data && data.error) ? data.error : ('请求失败（' + res.status + '）'));
          err.status = res.status;
          if (res.status === 401) {
            // 会话失效 / 未登录：回到访问密码弹窗
            setTimeout(function () { window.location.reload(); }, 60);
          }
          throw err;
        }
        return data;
      });
    });
  }

  /* ---------------- settings / theme / LLM status ---------------- */
  function normSettings(raw) {
    var s = raw && typeof raw === 'object' ? raw : {};
    var t = Number(s.temperature);
    if (isNaN(t)) t = 0.4;
    t = Math.max(0, Math.min(1.2, t));
    return {
      base_url: String(s.base_url || '').trim(),
      api_key: String(s.api_key || '').trim(),
      model: String(s.model || '').trim(),
      temperature: t,
      output_dir: String(s.output_dir || '').trim()
    };
  }
  function hasLLMConfig() {
    if (settings.base_url && settings.model) return true;
    return !!(config && config.llm_env && config.llm_env.available);
  }
  function llmPayload() {
    return {
      base_url: settings.base_url, api_key: settings.api_key,
      model: settings.model, temperature: settings.temperature
    };
  }
  function effectiveEngine() {
    return (llmState === 'ok' && enginePref === 'llm') ? 'llm' : 'local';
  }
  function setTestStatus(text, cls) {
    if (!el.llmTestStatus) return;
    el.llmTestStatus.textContent = text;
    el.llmTestStatus.className = 'test-status' + (cls ? ' ' + cls : '');
  }
  function updateBadge() {
    var badge = el.llmBadge;
    if (!badge) return;
    if (llmState === 'checking') {
      badge.textContent = 'LLM · 检测连接…';
      badge.className = 'chip on';
      badge.title = '正在检测 LLM 接口连通性';
    } else if (llmState === 'ok') {
      var m = (llmInfo && llmInfo.model) || settings.model || (config && config.llm_env && config.llm_env.model) || '';
      if (m.length > 22) m = m.slice(0, 21) + '…';
      badge.textContent = 'LLM · ' + m;
      badge.className = 'chip on';
      badge.title = 'LLM 连接正常，可在「生成方式」中选择 AI / LLM';
    } else if (llmState === 'error') {
      badge.textContent = 'LLM 连接异常';
      badge.className = 'chip bad';
      badge.title = 'LLM 接口连接失败：' + ((llmInfo && llmInfo.error) || '请检查设置');
    } else {
      badge.textContent = '本地提炼模式';
      badge.className = 'chip';
      badge.title = '未配置 LLM 接口，将使用内置的本地关键词提炼与结构兜底';
    }
  }
  function updateEngineUI() {
    if (!el.engineRow) return;
    var shown = effectiveEngine();
    $$('.engine-btn', el.engineRow).forEach(function (b) {
      b.classList.toggle('selected', b.getAttribute('data-engine') === shown);
    });
    var ok = llmState === 'ok';
    el.btnEngineLlm.classList.toggle('unavailable', !ok);
    el.btnEngineLlm.setAttribute('aria-disabled', ok ? 'false' : 'true');
    var sub = el.llmEngineSub, note = el.engineNote;
    if (llmState === 'checking') {
      sub.textContent = '检测连接中…';
      note.textContent = '正在检测 LLM 连接…';
    } else if (llmState === 'ok') {
      var m = (llmInfo && llmInfo.model) || settings.model || '';
      if (m.length > 16) m = m.slice(0, 15) + '…';
      sub.textContent = m ? ('已连接 · ' + m) : '已连接';
      note.textContent = 'LLM 连接正常，可自由选择生成方式';
    } else if (llmState === 'error') {
      sub.textContent = '连接失败 · 点击设置';
      note.textContent = 'LLM 连接异常，已回退本地提炼';
    } else {
      sub.textContent = '未配置密钥';
      note.textContent = '未配置密钥时默认本地提炼';
    }
  }
  function checkLLM(opts) {
    opts = opts || {};
    if (!hasLLMConfig()) {
      llmState = 'none'; llmInfo = null;
      updateEngineUI(); updateBadge();
      setTestStatus('未配置 LLM，默认使用本地提炼', '');
      if (!opts.silent) toast('未配置 LLM 接口，默认使用本地提炼');
      return Promise.resolve({ configured: false, available: false });
    }
    llmState = 'checking'; llmInfo = null;
    updateEngineUI(); updateBadge();
    setTestStatus('正在检测 LLM 连接…', 'testing');
    return api('/api/llm/test', { method: 'POST', body: { llm: opts.llm || llmPayload() } }).then(function (res) {
      if (res && res.available) {
        llmState = 'ok';
        llmInfo = { model: res.model, latency_ms: res.latency_ms, reply: res.reply || '' };
        setTestStatus('连接正常 · ' + (res.model || '') + (res.latency_ms ? (' · ' + res.latency_ms + ' ms') : ''), 'ok');
        if (opts.autoSelect || !enginePref) {
          enginePref = 'llm';
          writeStr(LS.engine, 'llm');
        }
        updateEngineUI(); updateBadge();
        if (!opts.silent) toast('LLM 连接正常' + (res.latency_ms ? '（' + res.latency_ms + ' ms）' : ''), 'success');
        return res;
      }
      llmState = 'error';
      llmInfo = { error: (res && res.error) || '连接失败' };
      setTestStatus('连接失败：' + String((res && res.error) || '未知错误').slice(0, 110), 'error');
      updateEngineUI(); updateBadge();
      if (!opts.silent) toast('LLM 连接失败，已回退本地提炼：' + String((res && res.error) || '').slice(0, 60), 'error', 4800);
      return res || { available: false };
    }).catch(function (err) {
      llmState = 'error';
      llmInfo = { error: err.message };
      setTestStatus('连接失败：' + err.message, 'error');
      updateEngineUI(); updateBadge();
      if (!opts.silent) toast('检测失败：' + err.message, 'error', 4500);
      return { available: false, error: err.message };
    });
  }
  function normThemeMode(v) {
    if (typeof v !== 'string') return null;
    if (v === '"auto"' || v === '"light"' || v === '"dark"') v = v.slice(1, -1);
    return (v === 'auto' || v === 'light' || v === 'dark') ? v : null;
  }
  function themeModeFromCookie() {
    try {
      var m = document.cookie.match(/(?:^|;\s*)ld_theme=(auto|light|dark)(?:;|$)/);
      return m ? m[1] : null;
    } catch (e) { return null; }
  }
  function storedThemeMode() {
    var v = null;
    try { v = normThemeMode(localStorage.getItem(LS.theme)); } catch (e) {}
    if (!v) v = themeModeFromCookie();
    return v;
  }
  function saveThemeModeLocal(mode) {
    try { localStorage.setItem(LS.theme, mode); } catch (e) {}
    try {
      var c = 'ld_theme=' + mode + '; Path=/; Max-Age=31536000; SameSite=Lax';
      if (location.protocol === 'https:') c += '; Secure';
      document.cookie = c;
    } catch (e) {}
  }
  function persistThemeMode(mode) {
    saveThemeModeLocal(mode);
    // 同时让服务端以 Set-Cookie 再写一次，避免某些环境 JS 写 Cookie 受限
    try {
      api('/api/prefs/theme', { method: 'POST', body: { theme: mode } }).catch(function () {});
    } catch (e) {}
  }
  function systemTheme() {
    try {
      return (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
    } catch (e) { return 'dark'; }
  }
  function effectiveTheme(mode) {
    if (mode === 'light') return 'light';
    if (mode === 'dark') return 'dark';
    return systemTheme();
  }
  function updateThemeButtons() {
    if (!el.themeSeg) return;
    $$('.theme-choice', el.themeSeg).forEach(function (b) {
      var active = b.getAttribute('data-theme-mode') === themeMode;
      b.classList.toggle('active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }
  function applyThemeMode(mode, persist) {
    themeMode = (mode === 'light' || mode === 'dark') ? mode : 'auto';
    theme = effectiveTheme(themeMode);
    document.documentElement.setAttribute('data-theme', theme);
    updateThemeButtons();
    if (persist) persistThemeMode(themeMode);
  }
  function updateOutputPath() {
    var p = settings.output_dir || (config && config.output_root) || state.output_root || './output';
    if (el.outputPath) el.outputPath.textContent = p;
  }

  /* ---------------- formats / text ---------------- */
  function updateFormatUI() {
    var hasWord = selectedFormats.indexOf('word') >= 0;
    var hasPpt = selectedFormats.indexOf('ppt') >= 0;
    $$('.fmt-btn[data-fmt]', el.formatRow).forEach(function (btn) {
      var f = btn.getAttribute('data-fmt');
      btn.classList.toggle('selected', f === 'word' ? hasWord : hasPpt);
    });
    var text;
    if (selectedFormats.length === 0 || selectedFormats.length === 2) text = 'Word + PPT';
    else if (hasWord) text = '仅 Word';
    else text = '仅 PPT';
    el.formatResult.textContent = text;
  }
  function getFormatsPayload() {
    var sel = selectedFormats.filter(function (f) { return f === 'word' || f === 'ppt'; });
    if (sel.length === 0 || sel.length === 2) return ['word', 'ppt'];
    return [sel[0]];
  }
  function splitTexts(v) {
    return String(v || '').split(/^\s*---\s*$/m).map(function (s) { return s.trim(); }).filter(Boolean);
  }
  function updateTextMeta() {
    var texts = splitTexts(el.textInput.value);
    var chars = texts.reduce(function (n, s) { return n + s.length; }, 0);
    el.textCount.textContent = chars + ' 字';
    el.taskCount.textContent = '将生成 ' + texts.length + ' 条任务';
  }

  /* ---------------- backgrounds ---------------- */
  function normBg(raw) {
    var b = raw && typeof raw === 'object' ? raw : {};
    return {
      id: String(b.id || 'theme'),
      scope: (b.scope === 'custom') ? 'custom' : 'global',
      word: b.word === undefined ? true : !!b.word,
      ppt: b.ppt === undefined ? true : !!b.ppt
    };
  }
  function bgById(id) {
    for (var i = 0; i < backgrounds.length; i++) if (backgrounds[i].id === id) return backgrounds[i];
    return null;
  }
  function bgScopeLabel(b) {
    if (!b || !b.id || b.id === 'theme') return '主题自带 · 全局';
    if (b.scope !== 'custom') return '全局 · Word + PPT';
    var arr = [];
    if (b.word) arr.push('Word');
    if (b.ppt) arr.push('PPT');
    return arr.length ? ('仅 ' + arr.join(' + ') + ' 生效') : '未选择工作区';
  }
  function renderBgSummary() {
    var item = bgById(bg.id) || { id: 'theme', name: '默认暗金主题', thumb: '/api/backgrounds/theme/thumb' };
    el.bgNowThumb.src = item.thumb || '/api/backgrounds/theme/thumb';
    el.bgNowThumb.onerror = function () { this.onerror = null; this.src = '/api/backgrounds/theme/thumb'; };
    el.bgNowName.textContent = item.name || '默认暗金主题';
    el.bgNowScope.textContent = bgScopeLabel(bg);
  }
  function renderBgGallery() {
    if (!el.bgGallery) return;
    var html = '';
    backgrounds.forEach(function (b) {
      var selected = bgDraft && b.id === bgDraft.id;
      html += '<button type="button" class="bg-tile' + (selected ? ' selected' : '') + '" data-bg-id="' + esc(b.id) + '">' +
        '<span class="bg-img"><img src="' + esc(b.thumb) + '" alt="" loading="lazy"></span>' +
        '<span class="bg-meta"><b>' + esc(b.name) + '</b><small>' +
        esc(b.kind === 'builtin' ? '内置背景' : (b.width ? (b.width + ' × ' + b.height) : '上传背景')) +
        '</small></span>' +
        '<span class="bg-tick">✓</span>' +
        (b.kind === 'custom' ? '<span class="bg-del" data-del-bg="' + esc(b.id) + '" title="删除这张背景">×</span>' : '') +
        '</button>';
    });
    html += '<button type="button" class="bg-tile bg-upload" id="bgUploadTile"' + (uploading ? ' disabled' : '') + '>' +
      '<span class="up-ico">' + (uploading ? '…' : '＋') + '</span>' +
      '<span class="up-text"><b>' + (uploading ? '上传中…' : '上传背景') + '</b><small>拖拽图片到此处，或点击选择</small></span>' +
      '</button>';
    el.bgGallery.innerHTML = html;
  }
  function renderScopeUI() {
    var isTheme = !bgDraft || bgDraft.id === 'theme';
    if (isTheme) {
      el.bgScopeSeg.classList.add('disabled');
      el.bgWorkspaces.classList.add('disabled');
    } else {
      el.bgScopeSeg.classList.remove('disabled');
      el.bgWorkspaces.classList.remove('disabled');
    }
    $$('.seg-btn', el.bgScopeSeg).forEach(function (b) {
      b.classList.toggle('active', bgDraft && b.getAttribute('data-scope') === bgDraft.scope);
    });
    $$('.ws-check', el.bgWorkspaces).forEach(function (b) {
      var key = b.getAttribute('data-ws');
      b.classList.toggle('selected', !!(bgDraft && bgDraft[key]));
    });
    var hint;
    if (isTheme) {
      hint = '默认暗金主题自带封面 / 内容 / 结语三套背景，不受作用范围设置影响；选择上方任意内置或上传背景后即可设置作用范围。';
    } else if (bgDraft.scope === 'global') {
      hint = '全局生效：Word 与 PPT 都使用所选背景（Word 自动淡化，PPT 自动叠加暗色遮罩）。';
    } else {
      var arr = [];
      if (bgDraft.word) arr.push('Word 文档');
      if (bgDraft.ppt) arr.push('PPT 演示');
      hint = '仅所选工作区生效：' + (arr.length ? arr.join(' / ') : '尚未选择（至少勾选一个）') + '。其他产物继续使用默认暗金主题。';
    }
    el.bgScopeHint.textContent = hint;
  }
  function openBgModal() {
    hideOverlays();
    bgDraft = normBg(bg);
    if (!bgById(bgDraft.id)) bgDraft.id = 'theme';
    renderBgGallery();
    renderScopeUI();
    el.bgOverlay.classList.remove('hidden');
  }
  function closeBgModal() { el.bgOverlay.classList.add('hidden'); bgDraft = null; }
  function applyBg() {
    if (!bgDraft) return;
    if (bgDraft.id === 'theme') {
      bg = { id: 'theme', scope: 'global', word: true, ppt: true };
    } else {
      if (bgDraft.scope === 'custom' && !bgDraft.word && !bgDraft.ppt) {
        toast('请至少勾选一个工作区（Word 或 PPT）', 'error');
        return;
      }
      bg = normBg(bgDraft);
    }
    writeJSON(LS.bg, bg);
    renderBgSummary();
    var item = bgById(bg.id);
    closeBgModal();
    toast('已应用背景：' + (item ? item.name : '默认暗金主题'), 'success');
  }
  function setDraftBg(id) {
    if (!bgDraft || !bgById(id)) return;
    bgDraft.id = id;
    if (id === 'theme') { bgDraft.scope = 'global'; bgDraft.word = true; bgDraft.ppt = true; }
    renderBgGallery();
    renderScopeUI();
  }
  function deleteBackground(id, ev) {
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    if (!window.confirm('删除这张上传背景？已生成的文件不受影响。')) return;
    api('/api/backgrounds/' + encodeURIComponent(id), { method: 'DELETE' }).then(function (res) {
      backgrounds = res.backgrounds || [];
      if (bgDraft && bgDraft.id === id) { bgDraft.id = 'theme'; bgDraft.scope = 'global'; bgDraft.word = true; bgDraft.ppt = true; }
      if (bg.id === id) { bg = { id: 'theme', scope: 'global', word: true, ppt: true }; writeJSON(LS.bg, bg); renderBgSummary(); }
      renderBgGallery();
      renderScopeUI();
      toast('已删除背景', 'success');
    }).catch(function (e) { toast('删除失败：' + e.message, 'error'); });
  }
  function uploadBgFiles(fileList) {
    var files = Array.prototype.slice.call(fileList || []);
    if (!files.length || uploading) return;
    var valid = files.filter(function (f) {
      return /^image\/(png|jpeg|webp)$/.test(f.type) && f.size <= 15 * 1024 * 1024;
    });
    if (valid.length < files.length) toast('已忽略不支持或超过 15 MB 的文件', 'error');
    if (!valid.length) return;
    uploading = true;
    renderBgGallery();
    var chain = Promise.resolve(), lastId = null, errors = [];
    valid.forEach(function (file) {
      chain = chain.then(function () {
        return new Promise(function (resolve) {
          var fr = new FileReader();
          fr.onload = function () {
            api('/api/backgrounds', { method: 'POST', body: { filename: file.name, data: fr.result } }).then(function (res) {
              backgrounds = res.backgrounds || backgrounds;
              lastId = res.item.id;
              resolve();
            }).catch(function (err) { errors.push(file.name + '：' + err.message); resolve(); });
          };
          fr.onerror = function () { errors.push(file.name + '：读取失败'); resolve(); };
          fr.readAsDataURL(file);
        });
      });
    });
    chain.then(function () {
      uploading = false;
      if (lastId && bgDraft) {
        bgDraft.id = lastId;
        bgDraft.scope = (bgDraft.scope === 'custom') ? 'custom' : 'global';
        if (!bgDraft.word && !bgDraft.ppt) { bgDraft.word = true; bgDraft.ppt = true; }
      }
      renderBgGallery();
      renderScopeUI();
      if (errors.length) toast('部分上传失败：' + errors[0], 'error', 5000);
      if (lastId) toast('背景已上传，点击「应用背景」使用', 'success');
      if (el.bgFileInput) el.bgFileInput.value = '';
    });
  }

  /* ---------------- queue rendering ---------------- */
  function renderCounts() {
    var c = state.counts || {};
    var queued = c.queued || 0, running = c.running || 0, done = c.done || 0, error = c.error || 0;
    var total = (state.jobs || []).length;
    el.cAll.textContent = total;
    el.cActive.textContent = queued + running;
    el.cDone.textContent = done;
    el.cError.textContent = error;
    el.heroQueued.textContent = queued;
    el.heroDone.textContent = done;
    el.heroTotal.textContent = total;
  }
  function jobMatchFilter(j) {
    if (queueFilter === 'all') return true;
    if (queueFilter === 'active') return j.status === 'queued' || j.status === 'running';
    if (queueFilter === 'done') return j.status === 'done';
    if (queueFilter === 'error') return j.status === 'error';
    return true;
  }
  function stepsHTML(j) {
    var fmts = j.formats || [];
    var defs = [{ n: 1, label: '关键词' }, { n: 2, label: '结构' }];
    if (fmts.indexOf('word') >= 0) defs.push({ n: 3, label: 'Word' });
    if (fmts.indexOf('ppt') >= 0) defs.push({ n: 4, label: 'PPT' });
    var step = Number(j.step) || 0;
    return '<div class="steps">' + defs.map(function (s) {
      var cls = '';
      if (j.status === 'done' || step > s.n) cls = 'done';
      else if (j.status === 'running' && step === s.n) cls = 'active';
      else if (j.status === 'error' && step === s.n) cls = 'error';
      return '<div class="step ' + cls + '"><span class="step-bar"></span><span class="step-lab">' + s.label + '</span></div>';
    }).join('') + '</div>';
  }
  function fileBtn(j, f) {
    var kind = f.kind || '';
    var cls = kind === 'docx' ? 'doc' : (kind === 'pptx' ? 'ppt' : 'aux');
    var k = kind === 'docx' ? 'W' : (kind === 'pptx' ? 'P' : (kind === 'json' ? '{}' : 'T'));
    var label = kind === 'docx' ? 'Word 文档' : (kind === 'pptx' ? 'PPT 演示' : (kind === 'json' ? '关键词 / 结构' : '原文'));
    var href = '/api/jobs/' + encodeURIComponent(j.id) + '/download?name=' + encodeURIComponent(f.name);
    return '<a class="file-btn ' + cls + '" href="' + href + '" download="' + esc(f.name) + '" title="' + esc(f.name) + '">' +
      '<span class="k">' + k + '</span>' + label + '<span class="sz">' + fmtSize(f.size) + '</span></a>';
  }
  function jobBgLabel(jb) {
    if (!jb || !jb.id || jb.id === 'theme') return '';
    if (jb.scope === 'custom') {
      var arr = [];
      if (jb.word) arr.push('Word');
      if (jb.ppt) arr.push('PPT');
      return (jb.name || '自定义背景') + '（' + (arr.length ? '仅 ' + arr.join(' + ') : '未选') + '）';
    }
    return (jb.name || '自定义背景') + '（全局）';
  }
  function jobCardHTML(j, idx) {
    var status = j.status || 'queued';
    var statusText = { queued: '排队中', running: '处理中', done: '已完成', error: '失败' }[status] || status;
    var badges = (j.formats || []).map(function (f) {
      return '<span class="badge ' + esc(f) + '">' + (f === 'word' ? 'Word' : 'PPT') + '</span>';
    }).join('');

    var head = '<div class="job-top">' +
      '<span class="job-index">' + pad2(idx + 1) + '</span>' +
      '<span class="job-title" title="' + esc(j.preview || '') + '">' + esc(j.title || '队列任务') + '</span>' +
      badges + '<span class="status ' + esc(status) + '">' + statusText + '</span></div>';

    var stageMain = '';
    if (status === 'running') {
      stageMain = esc(j.stage || '处理中…');
    } else if (status === 'queued') {
      stageMain = j.position ? (j.position === 1 ? '等待中 · 下一位执行' : ('等待中 · 队列第 ' + j.position + ' 位')) : '等待中';
    } else if (status === 'done') {
      var srcK = (j.source && j.source.keywords === 'llm') ? 'LLM' : '本地';
      var srcS = (j.source && j.source.structure === 'llm') ? 'LLM' : '本地';
      stageMain = '已完成 · 关键词 / 结构：' + srcK + ' / ' + srcS;
    } else {
      stageMain = esc(j.stage || '失败');
    }
    var stage = '<div class="job-stage"><span class="msg">' + stageMain + '</span></div>' + stepsHTML(j);

    var extra = '';
    if (j.message && status !== 'done') extra += '<div class="job-message">' + esc(j.message) + '</div>';
    if (j.warning) extra += '<div class="job-warning">⚠ ' + esc(j.warning) + '</div>';
    if (j.error && status === 'error') extra += '<div class="job-error">' + esc(j.error) + '</div>';

    var files = '';
    if (j.files && j.files.length) {
      files = '<div class="job-files">' + j.files.map(function (f) { return fileBtn(j, f); }).join('') + '</div>';
    }

    var metaBits = [];
    if (j.created_at) metaBits.push('创建 ' + fmtTime(j.created_at));
    if (j.started_at) metaBits.push('开始 ' + fmtTime(j.started_at));
    if (j.finished_at) metaBits.push('完成 ' + fmtTime(j.finished_at));
    var bgl = jobBgLabel(j.background);
    if (bgl) metaBits.push('背景 ' + bgl);

    var actions = '';
    if (status === 'queued') {
      actions += '<button class="mini-btn promote" data-act="promote" data-id="' + esc(j.id) + '"' +
        (j.can_promote ? '' : ' disabled') + '>' + (j.can_promote ? '插队 ↑' : '已置顶') + '</button>';
    }
    if (j.output_dir) {
      actions += '<button class="mini-btn" data-act="open" data-id="' + esc(j.id) + '">打开文件夹</button>';
    }
    if (status !== 'running') {
      actions += '<button class="mini-btn danger" data-act="delete" data-id="' + esc(j.id) + '">' +
        (status === 'queued' ? '删除' : '移除') + '</button>';
    }

    var foot = '<div class="job-foot"><div class="job-meta">' + esc(metaBits.join(' · ')) + '</div>' +
      '<div class="job-actions">' + actions + '</div></div>';

    return '<div class="job-card ' + esc(status) + '" data-id="' + esc(j.id) + '">' + head + stage + extra + files + foot + '</div>';
  }
  function renderJobs() {
    var all = state.jobs || [];
    var list = el.jobList;
    var visible = all.filter(jobMatchFilter);
    if (visible.length === 0) {
      el.emptyState.style.display = 'block';
      if (all.length === 0) {
        el.emptyTitle.textContent = '队列为空';
        el.emptyDesc.innerHTML = '在左侧粘贴文本、确认生成方式与背景，点击「开始任务」<br>也可以先点「填入示例文本」看看效果。';
      } else {
        el.emptyTitle.textContent = '这里暂时没有任务';
        el.emptyDesc.innerHTML = '当前筛选条件下没有任务，切换上方标签查看其他任务。';
      }
      list.innerHTML = '';
      list.__lastHTML = '';
      return;
    }
    el.emptyState.style.display = 'none';
    var html = visible.map(function (j, i) { return jobCardHTML(j, i); }).join('');
    if (list.__lastHTML !== html) {
      var top = list.scrollTop;
      list.innerHTML = html;
      list.scrollTop = top;
      list.__lastHTML = html;
    }
  }
  function applyJobsPayload(data) {
    state.jobs = data.jobs || [];
    state.counts = data.counts || {};
    state.output_root = data.output_root || state.output_root;
    if (el.livePill) el.livePill.classList.remove('offline');
    if (el.liveText) el.liveText.textContent = '实时同步';
    renderCounts();
    renderJobs();
    updateOutputPath();
  }
  function refreshJobs() {
    if (fetchBusy) return;
    fetchBusy = true;
    api('/api/jobs').then(function (data) {
      applyJobsPayload(data);
    }).catch(function (e) {
      if (el.livePill) el.livePill.classList.add('offline');
      if (el.liveText) el.liveText.textContent = '连接中断';
    }).then(function () { fetchBusy = false; });
  }

  /* ---------------- submit / actions ---------------- */
  function setSubmitBusy(b) {
    el.btnSubmit.disabled = b;
    el.btnSubmit.innerHTML = b ? '正在加入队列…' : '开始任务 <span class="kbd">⌘ / Ctrl + Enter</span>';
  }
  function submitTask() {
    if (submitting) return;
    var texts = splitTexts(el.textInput.value);
    if (!texts.length) {
      toast('请先粘贴要处理的文本', 'error');
      el.textInput.focus();
      return;
    }
    var formats = getFormatsPayload();
    var eng = effectiveEngine();
    var bpay = { id: bg.id, scope: bg.scope, word: !!bg.word, ppt: !!bg.ppt };
    if (bg.id === 'theme') bpay = { id: 'theme', scope: 'global', word: true, ppt: true };
    var payload = {
      texts: texts, formats: formats, output_dir: settings.output_dir || '',
      engine: eng,
      llm: llmPayload(),
      background: bpay
    };
    submitting = true;
    setSubmitBusy(true);
    api('/api/jobs', { method: 'POST', body: payload }).then(function (data) {
      applyJobsPayload(data);
      el.textInput.value = '';
      updateTextMeta();
      var ftext = formats.length === 2 ? 'Word + PPT' : (formats[0] === 'word' ? 'Word' : 'PPT');
      var etext = eng === 'llm' ? 'AI / LLM' : '本地提炼';
      var bitem = bgById(bg.id);
      var blabel = (bg.id === 'theme') ? '' : (' · 背景 ' + (bitem ? bitem.name : '') + ' · ' + bgScopeLabel(bg));
      toast('已加入队列：' + texts.length + ' 条任务（' + etext + ' · ' + ftext + blabel + '）', 'success', 3600);
    }).catch(function (e) {
      toast('提交失败：' + e.message, 'error', 4500);
    }).then(function () {
      submitting = false;
      setSubmitBusy(false);
    });
  }
  function findJob(id) {
    for (var i = 0; i < (state.jobs || []).length; i++) if (state.jobs[i].id === id) return state.jobs[i];
    return null;
  }
  function onJobAction(ev) {
    var btn = ev.target.closest ? ev.target.closest('button[data-act]') : null;
    if (!btn) return;
    var act = btn.getAttribute('data-act'), id = btn.getAttribute('data-id');
    var job = findJob(id);
    if (act === 'promote') {
      api('/api/jobs/' + id + '/promote', { method: 'POST', body: {} }).then(function (data) {
        applyJobsPayload(data);
        toast('已插队到等待队列最前', 'success');
      }).catch(function (e) { toast(e.message, 'error'); refreshJobs(); });
    } else if (act === 'delete') {
      if (job && job.status !== 'queued') {
        if (!window.confirm('从列表移除这条任务记录？已生成的文件会保留在输出目录。')) return;
      }
      api('/api/jobs/' + id, { method: 'DELETE' }).then(function (data) {
        applyJobsPayload(data);
        toast('已移除任务记录');
      }).catch(function (e) { toast(e.message, 'error'); refreshJobs(); });
    } else if (act === 'open') {
      api('/api/jobs/' + id + '/open', { method: 'POST', body: {} }).then(function (data) {
        if (!data.ok) toast('打开目录失败：' + (data.error || ''), 'error');
      }).catch(function (e) { toast(e.message, 'error'); });
    }
  }

  /* ---------------- overlays ---------------- */
  function hideOverlays(except) {
    [el.bgOverlay, el.infoOverlay, el.settingsOverlay].forEach(function (node) {
      if (node && node !== except) node.classList.add('hidden');
    });
  }
  function openInfoModal() {
    hideOverlays(el.infoOverlay);
    el.infoOverlay.classList.remove('hidden');
  }
  function openSettings() {
    hideOverlays(el.settingsOverlay);
    el.setBase.value = settings.base_url || '';
    el.setKey.value = settings.api_key || '';
    el.setModel.value = settings.model || '';
    el.setTemp.value = (settings.temperature === undefined ? 0.4 : settings.temperature);
    el.setOut.value = settings.output_dir || '';
    if (llmState === 'ok') {
      setTestStatus('当前连接正常 · ' + ((llmInfo && llmInfo.model) || '') , 'ok');
    } else if (llmState === 'error') {
      setTestStatus('当前连接失败 · 修改后可点「测试连接」', 'error');
    } else if (llmState === 'checking') {
      setTestStatus('正在检测连接…', 'testing');
    } else {
      setTestStatus('保存设置时会自动检测连接', '');
    }
    el.settingsOverlay.classList.remove('hidden');
    setTimeout(function () { el.setBase.focus(); }, 30);
  }
  function closeSettings() { el.settingsOverlay.classList.add('hidden'); }
  function draftLLMFromModal() {
    var t = Number(el.setTemp.value);
    if (isNaN(t)) t = 0.4;
    return normSettings({
      base_url: el.setBase.value, api_key: el.setKey.value, model: el.setModel.value,
      temperature: t, output_dir: el.setOut.value
    });
  }
  function testFieldsLLM() {
    var draft = draftLLMFromModal();
    var draftLLM = { base_url: draft.base_url, api_key: draft.api_key, model: draft.model, temperature: draft.temperature };
    var cfgPresent = !!(draft.base_url && draft.model) || !!(config && config.llm_env && config.llm_env.available);
    if (!cfgPresent) {
      setTestStatus('未配置接口地址或模型', 'error');
      toast('未配置 LLM 接口，当前使用本地提炼', 'error');
      return;
    }
    el.btnTestLLM.disabled = true;
    setTestStatus('正在检测连接…', 'testing');
    api('/api/llm/test', { method: 'POST', body: { llm: draftLLM } }).then(function (res) {
      if (res && res.available) {
        setTestStatus('连接正常 · ' + (res.model || '') + (res.latency_ms ? (' · ' + res.latency_ms + ' ms') : ''), 'ok');
        toast('连接正常，可保存设置', 'success');
      } else {
        setTestStatus('连接失败：' + String((res && res.error) || '未知错误').slice(0, 110), 'error');
        toast('连接失败：' + String((res && res.error) || '').slice(0, 70), 'error', 4500);
      }
    }).catch(function (e) {
      setTestStatus('连接失败：' + e.message, 'error');
      toast('连接失败：' + e.message, 'error', 4500);
    }).then(function () { el.btnTestLLM.disabled = false; });
  }
  function saveSettingsFromModal() {
    settings = draftLLMFromModal();
    writeJSON(LS.settings, settings);
    updateOutputPath();
    el.btnSaveSettings.disabled = true;
    el.btnSaveSettings.textContent = '检测连接中…';
    checkLLM({ silent: false, autoSelect: true }).then(function () {
      el.btnSaveSettings.disabled = false;
      el.btnSaveSettings.textContent = '保存设置';
      closeSettings();
      updateOutputPath();
    });
  }
  function closeAnyOverlay() {
    if (!el.infoOverlay.classList.contains('hidden')) { el.infoOverlay.classList.add('hidden'); return true; }
    if (!el.settingsOverlay.classList.contains('hidden')) { closeSettings(); return true; }
    if (!el.bgOverlay.classList.contains('hidden')) { closeBgModal(); return true; }
    return false;
  }

  /* ---------------- cache + bind + init ---------------- */
  function cacheElements() {
    el.brandHome = $('#brandHome');
    el.llmBadge = $('#llmBadge'); el.themeSeg = $('#themeSeg');
    el.btnSettings = $('#btnSettings');
    el.navStudio = $('#navStudio'); el.navLibrary = $('#navLibrary'); el.navModes = $('#navModes');
    el.heroQueued = $('#heroQueued'); el.heroDone = $('#heroDone'); el.heroTotal = $('#heroTotal');
    el.textInput = $('#textInput'); el.textCount = $('#textCount'); el.taskCount = $('#taskCount'); el.btnSample = $('#btnSample');
    el.engineRow = $('#engineRow'); el.btnEngineLlm = $('#btnEngineLlm'); el.llmEngineSub = $('#llmEngineSub');
    el.engineNote = $('#engineNote'); el.engineHint = $('#engineHint');
    el.formatRow = $('#formatRow'); el.formatResult = $('#formatResult');
    el.btnOpenBg = $('#btnOpenBg'); el.bgSummary = $('#bgSummary');
    el.bgNowThumb = $('#bgNowThumb'); el.bgNowName = $('#bgNowName'); el.bgNowScope = $('#bgNowScope');
    el.btnSubmit = $('#btnSubmit');
    el.queueTabs = $('#queueTabs'); el.cAll = $('#cAll'); el.cActive = $('#cActive'); el.cDone = $('#cDone'); el.cError = $('#cError');
    el.livePill = $('.live-pill'); el.liveText = $('#liveText');
    el.jobList = $('#jobList'); el.emptyState = $('#emptyState'); el.emptyTitle = $('#emptyTitle'); el.emptyDesc = $('#emptyDesc');
    el.outputPath = $('#outputPath'); el.btnRefresh = $('#btnRefresh'); el.btnOpenOut = $('#btnOpenOut'); el.btnCopyOut = $('#btnCopyOut');
    el.bgOverlay = $('#bgOverlay'); el.bgGallery = $('#bgGallery'); el.bgFileInput = $('#bgFileInput');
    el.btnBgClose = $('#btnBgClose'); el.btnBgCancel = $('#btnBgCancel'); el.btnBgApply = $('#btnBgApply');
    el.bgScopeSeg = $('#bgScopeSeg'); el.bgWorkspaces = $('#bgWorkspaces'); el.bgScopeHint = $('#bgScopeHint');
    el.infoOverlay = $('#infoOverlay'); el.btnInfoClose = $('#btnInfoClose'); el.btnInfoClose2 = $('#btnInfoClose2');
    el.settingsOverlay = $('#settingsOverlay'); el.btnCloseSettings = $('#btnCloseSettings');
    el.btnCancelSettings = $('#btnCancelSettings'); el.btnSaveSettings = $('#btnSaveSettings');
    el.setBase = $('#setBase'); el.setKey = $('#setKey'); el.setModel = $('#setModel'); el.setTemp = $('#setTemp'); el.setOut = $('#setOut');
    el.pillDeepseek = $('#pillDeepseek'); el.pillOpenai = $('#pillOpenai'); el.pillClear = $('#pillClear');
    el.btnTestLLM = $('#btnTestLLM'); el.llmTestStatus = $('#llmTestStatus');
    el.btnOpenModesFromSettings = $('#btnOpenModesFromSettings');
    el.toastBucket = $('#toastBucket');
  }
  function bindEvents() {
    if (el.brandHome) el.brandHome.addEventListener('click', function (e) { e.preventDefault(); window.scrollTo({ top: 0, behavior: 'smooth' }); });
    el.navStudio.addEventListener('click', function () { window.scrollTo({ top: 0, behavior: 'smooth' }); });
    el.navLibrary.addEventListener('click', openBgModal);
    el.navModes.addEventListener('click', openInfoModal);
    el.btnSettings.addEventListener('click', openSettings);
    if (el.themeSeg) el.themeSeg.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.theme-choice') : null;
      if (!b) return;
      // 手动选择后清除 URL 的 ?theme= 临时参数，刷新时以保存的选择为准
      try {
        var u = new URL(location.href);
        if (u.searchParams.has('theme')) {
          u.searchParams.delete('theme');
          history.replaceState(null, '', u.pathname + (u.searchParams.toString() ? ('?' + u.searchParams.toString()) : '') + u.hash);
        }
      } catch (err) {}
      themeLockedByQuery = false;
      applyThemeMode(b.getAttribute('data-theme-mode'), true);
    });

    el.btnCloseSettings.addEventListener('click', closeSettings);
    el.btnCancelSettings.addEventListener('click', closeSettings);
    el.btnSaveSettings.addEventListener('click', saveSettingsFromModal);
    el.btnTestLLM.addEventListener('click', testFieldsLLM);
    el.btnOpenModesFromSettings.addEventListener('click', function () { el.settingsOverlay.classList.add('hidden'); openInfoModal(); });
    el.pillDeepseek.addEventListener('click', function () { el.setBase.value = 'https://api.deepseek.com/v1'; el.setModel.value = 'deepseek-chat'; setTestStatus('已填入 DeepSeek 模板，保存时会自动检测连接', ''); });
    el.pillOpenai.addEventListener('click', function () { el.setBase.value = 'https://api.openai.com/v1'; el.setModel.value = 'gpt-4o-mini'; setTestStatus('已填入 OpenAI 模板，保存时会自动检测连接', ''); });
    el.pillClear.addEventListener('click', function () { el.setBase.value = ''; el.setKey.value = ''; el.setModel.value = ''; el.setTemp.value = 0.4; setTestStatus('已清空 LLM 字段，保存后使用本地提炼', ''); });

    el.btnInfoClose.addEventListener('click', function () { el.infoOverlay.classList.add('hidden'); });
    el.btnInfoClose2.addEventListener('click', function () { el.infoOverlay.classList.add('hidden'); });
    el.btnBgClose.addEventListener('click', closeBgModal);
    el.btnBgCancel.addEventListener('click', closeBgModal);
    el.btnBgApply.addEventListener('click', applyBg);
    el.btnOpenBg.addEventListener('click', openBgModal);
    el.bgSummary.addEventListener('click', openBgModal);

    [el.settingsOverlay, el.infoOverlay, el.bgOverlay].forEach(function (ov) {
      ov.addEventListener('click', function (e) {
        if (e.target !== ov) return;
        if (ov === el.bgOverlay) closeBgModal();
        else ov.classList.add('hidden');
      });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { if (closeAnyOverlay()) { e.preventDefault(); } return; }
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        if (!el.bgOverlay.classList.contains('hidden') || !el.infoOverlay.classList.contains('hidden') || !el.settingsOverlay.classList.contains('hidden')) return;
        e.preventDefault();
        submitTask();
      }
    });

    el.textInput.addEventListener('input', updateTextMeta);
    el.btnSample.addEventListener('click', function () {
      el.textInput.value = SAMPLE;
      updateTextMeta();
      el.textInput.focus();
      toast('已填入示例文本（可直接点击「开始任务」）');
    });

    // engine toggle
    el.engineRow.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.engine-btn') : null;
      if (!b) return;
      var eng = b.getAttribute('data-engine');
      if (eng === 'llm') {
        if (llmState === 'checking') { toast('正在检测 LLM 连接，请稍候'); return; }
        if (llmState !== 'ok') {
          toast(llmState === 'error' ? 'LLM 连接异常，请在设置中检查或改用本地提炼' : '请先在设置中配置 LLM 并检测连接成功', 'error');
          openSettings();
          return;
        }
        enginePref = 'llm';
      } else {
        enginePref = 'local';
      }
      writeStr(LS.engine, enginePref);
      updateEngineUI();
    });

    el.formatRow.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.fmt-btn[data-fmt]') : null;
      if (!btn) return;
      var f = btn.getAttribute('data-fmt');
      var i = selectedFormats.indexOf(f);
      if (i >= 0) selectedFormats.splice(i, 1); else selectedFormats.push(f);
      writeJSON(LS.formats, selectedFormats);
      updateFormatUI();
    });

    // background modal events
    el.bgGallery.addEventListener('click', function (e) {
      var del = e.target.closest ? e.target.closest('.bg-del') : null;
      if (del) { deleteBackground(del.getAttribute('data-del-bg'), e); return; }
      if (e.target.closest && e.target.closest('#bgUploadTile')) { el.bgFileInput.click(); return; }
      var tile = e.target.closest ? e.target.closest('.bg-tile[data-bg-id]') : null;
      if (tile) setDraftBg(tile.getAttribute('data-bg-id'));
    });
    el.bgFileInput.addEventListener('change', function () { uploadBgFiles(el.bgFileInput.files); });
    el.bgGallery.addEventListener('dragover', function (e) { e.preventDefault(); el.bgGallery.classList.add('dragover'); });
    el.bgGallery.addEventListener('dragleave', function (e) { if (e.target === el.bgGallery) el.bgGallery.classList.remove('dragover'); });
    el.bgGallery.addEventListener('drop', function (e) {
      e.preventDefault(); el.bgGallery.classList.remove('dragover');
      if (e.dataTransfer && e.dataTransfer.files) uploadBgFiles(e.dataTransfer.files);
    });
    el.bgScopeSeg.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.seg-btn') : null;
      if (!b || !bgDraft || bgDraft.id === 'theme') return;
      bgDraft.scope = b.getAttribute('data-scope') === 'custom' ? 'custom' : 'global';
      renderScopeUI();
    });
    el.bgWorkspaces.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.ws-check') : null;
      if (!b || !bgDraft || bgDraft.id === 'theme') return;
      if (!bgDraft.word && !bgDraft.ppt) { bgDraft.word = true; bgDraft.ppt = true; }
      var key = b.getAttribute('data-ws');
      var other = key === 'word' ? 'ppt' : 'word';
      if (bgDraft[key] && !bgDraft[other]) { toast('至少保留一个工作区', 'error'); return; }
      bgDraft[key] = !bgDraft[key];
      if (!bgDraft.word && !bgDraft.ppt) { bgDraft.word = true; bgDraft.ppt = true; }
      renderScopeUI();
    });

    el.queueTabs.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('.qtab') : null;
      if (!b) return;
      queueFilter = b.getAttribute('data-filter') || 'all';
      $$('.qtab', el.queueTabs).forEach(function (x) { x.classList.toggle('active', x === b); });
      renderJobs();
    });
    el.btnRefresh.addEventListener('click', function () { fetchBusy = false; refreshJobs(); });
    el.btnOpenOut.addEventListener('click', function () {
      api('/api/open-output', { method: 'POST', body: { output_dir: settings.output_dir || '' } }).then(function (data) {
        if (!data.ok) toast('打开目录失败：' + (data.error || ''), 'error');
        else toast('已打开：' + data.path, 'success');
      }).catch(function (e) { toast(e.message, 'error'); });
    });
    el.btnCopyOut.addEventListener('click', function () {
      var p = el.outputPath.textContent || '';
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(p).then(function () { toast('输出路径已复制', 'success'); },
          function () { toast('复制失败', 'error'); });
      } else { toast('当前浏览器不支持自动复制', 'error'); }
    });
    el.jobList.addEventListener('click', onJobAction);
    el.btnSubmit.addEventListener('click', submitTask);
    document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'visible') refreshJobs(); });
  }
  function init() {
    cacheElements();
    bindEvents();
    settings = normSettings(settings);
    selectedFormats = selectedFormats.filter(function (f) { return f === 'word' || f === 'ppt'; });
    bg = normBg(bg);
    var qp = new URLSearchParams(location.search);
    var qpTheme = qp.get('theme');
    var useQueryTheme = (qpTheme === 'light' || qpTheme === 'dark');
    var savedThemeMode = storedThemeMode();
    if (savedThemeMode) saveThemeModeLocal(savedThemeMode);
    if (useQueryTheme) {
      applyThemeMode(qpTheme, false);
      themeLockedByQuery = true;
    } else {
      applyThemeMode(savedThemeMode || 'auto', false);
    }
    if (window.matchMedia) {
      var mqLight = window.matchMedia('(prefers-color-scheme: light)');
      var onSystemTheme = function (ev) {
        if (themeLockedByQuery || themeMode !== 'auto') return;
        theme = ev.matches ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', theme);
      };
      if (mqLight.addEventListener) mqLight.addEventListener('change', onSystemTheme);
      else if (mqLight.addListener) mqLight.addListener(onSystemTheme);
    }
    window.addEventListener('storage', function (ev) {
      if (ev.key !== LS.theme) return;
      var nm = normThemeMode(ev.newValue);
      if (nm) {
        themeLockedByQuery = false;
        applyThemeMode(nm, false);
      }
    });
    updateFormatUI();
    updateTextMeta();
    updateOutputPath();
    renderBgSummary();
    updateEngineUI();
    updateBadge();

    api('/api/config').then(function (cfg) {
      config = cfg;
      updateBadge();
      updateOutputPath();
      updateEngineUI();
      // check LLM connectivity if config exists (browser settings or server env)
      var p = hasLLMConfig() ? checkLLM({ silent: true, autoSelect: false }) : Promise.resolve();
      return p.then(function () {
        return api('/api/backgrounds').catch(function () { return { backgrounds: [] }; });
      });
    }).then(function (res) {
      if (res && res.backgrounds) {
        backgrounds = res.backgrounds || [];
        if (!bgById(bg.id)) { bg = { id: 'theme', scope: 'global', word: true, ppt: true }; writeJSON(LS.bg, bg); }
        renderBgSummary();
      }
      refreshJobs();
      var openParam = qp.get('open');
      if (openParam === 'bg') setTimeout(openBgModal, 180);
      else if (openParam === 'info') setTimeout(openInfoModal, 120);
      else if (openParam === 'settings') setTimeout(openSettings, 120);
    }).catch(function (e) {
      toast('无法连接本地服务：' + e.message, 'error', 5000);
      updateBadge();
      updateEngineUI();
      refreshJobs();
    });
    setInterval(function () { if (document.visibilityState === 'visible') refreshJobs(); }, 1500);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
