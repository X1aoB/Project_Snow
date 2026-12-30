// Offline test export only. No user data, no requests reach a remote service.
(async () => {
  "use strict";
  const fixture = __LOCAL_PROFILE__;
  const cold = window.SnowPhone?.letterWorker === true;
  const log = name => window.SnowNative.postMessage("QA:" + name);
  const step = name => window.SnowNative.postMessage("STEP:" + name);
  document.addEventListener("freeze",() => step("freeze"));
  document.addEventListener("resume",() => step("resume"));
  addEventListener("snow:phone-letter-handoff", () => step("handoff"));
  addEventListener("snow:phone-letter-released", () => step("released"));
  addEventListener("snow:phone-letter-return", () => step("returned"));
  // Test-only timings. Observe the same Web Locks calls as the original
  // job. Never print their names, options, owners, credentials or contents.
  // Report categories only. Keep the actual Intl return value, lock
  // options, storage keys, payloads and database names inside this page.
  const zone = () => {
    try {
      const name = new Intl.DateTimeFormat().resolvedOptions().timeZone;
      step(!name ? "zone_missing" : /^[a-zA-Z0-9_+/-]{1,80}$/.test(name) ? "zone_valid" : "zone_invalid");
    } catch { step("zone_exception"); }
  };
  zone();
  step(navigator.locks?.request ? "locks_available" : "locks_unavailable");
  step(window.isSecureContext ? "secure_context" : "insecure_context");
  let seeding = true;
  if (window.indexedDB) {
    const original = indexedDB.open.bind(indexedDB);
    indexedDB.open = (...args) => {
      const regular = !seeding;
      const match = fixture.databases.find(db=>db.name===args[0]);
      const kind = !regular ? "seed" : !match ? "other" :
        match.stores.some(s=>s.name==="messages") ? "messages" :
        match.stores.some(s=>s.name==="spaces") ? "registry" : "groups";
      const emit = event=>step("db_"+kind+"_"+event);
      let request;
      try { request = original(...args); } catch(error) { emit("threw"); throw error; }
      emit("open");
      // Observation only. Never abort, resolve or delay a transaction.
      const mark = performance.now();
      const timer = setTimeout(()=>emit("still_waiting"),4000);
      for (const type of ["upgradeneeded","success","blocked","error"]) {
        request.addEventListener(type,()=>{
          emit(type);
          if (type==="success" || type==="error") clearTimeout(timer);
          if (type==="success") {
            emit(performance.now()-mark>=4000 ? "over_limit" : "in_window");
            const db = request.result;
            db.addEventListener("abort",()=>emit("tx_abort"));
            db.addEventListener("error",()=>emit("tx_error"));
            db.addEventListener("close",()=>emit("closed"));
            db.addEventListener("versionchange",()=>emit("version_change"));
          }
        },{once:true});
      }
      return request;
    };
  } else step("idb_missing");
  const alerts = document.getElementById("system-banner");
  if (alerts) new MutationObserver(()=>{
    if (alerts.innerText.includes("浏览器不让保存")) step("storage_unavailable");
  }).observe(alerts,{childList:true,subtree:true,characterData:true});
  const writer = "project-snow-public:writer:v1";
  if (navigator.locks) {
    const request = navigator.locks.request.bind(navigator.locks);
    const query = () => navigator.locks.query().then(snapshot => {
      step(snapshot.held.some(row => row.name === writer) ? "writer_held" : "writer_free");
      if (snapshot.pending.some(row => row.name === writer)) step("writer_queued");
    }).catch(() => step("query_error"));
    navigator.locks.request = (name, ...args) => {
      if (name !== writer) return request(name,...args);
      const run = args.pop(), signal = args[0]?.signal;
      step(signal ? "restore_requested" : "writer_requested");
      signal?.addEventListener("abort", () => {step("restore_abort");void query();},{once:true});
      const promise = request(name,...args,lock => {
        step(!lock ? "writer_busy" : signal ? "restore_acquired" : "writer_acquired");
        return run(lock);
      });
      promise.then(() => step("writer_ended"),e => step(e?.name === "AbortError" ? "writer_aborted" : "writer_failed"));
      return promise;
    };
    addEventListener("snow:phone-letter-return", () => {
      if (!cold && localStorage.getItem("qa-lock-wait") === "1") {
        localStorage.removeItem("qa-lock-wait");
        void navigator.locks.request(writer, async () => {
          step("hold_start");
          await new Promise(res => setTimeout(res,10000));
          step("hold_end");
        });
      }
      void query();
      setTimeout(query,1000);
      setTimeout(query,8500);
    });
    addEventListener("snow:open-room",() => step("open_room"));
    const banner = document.getElementById("tab-session-banner");
    let serial = 0;
    const sample = event => {
      const at = Date.now();
      const prefix = ["STATE",event,++serial,at,Number(!document.hidden),Number(banner && !banner.hidden)].join(":");
      const send = (held, pending) => window.SnowNative.postMessage(
        [prefix,held,pending,Math.max(0,Date.now()-at)].join(":"));
      send("x","x");
      navigator.locks.query().then(snapshot => {
        const count = list => list.filter(row => row.name === writer).length;
        send(count(snapshot.held),count(snapshot.pending));
      }).catch(() => step("query_error"));
    };
    for (const [target,event,tag] of [
      [window,"snow:phone-letter-return","return"], [window,"snow:resume","native"],
      [document,"resume","resume"], [document,"freeze","freeze"],
      [document,"visibilitychange","visibility"], [window,"snow:open-room","room"]
    ]) target.addEventListener(event, () => sample(tag),true);

    if (banner) new MutationObserver(() => step(banner.hidden ? "writable" : "readonly"))
      .observe(banner,{attributes:true,attributeFilter:["hidden"]});
  }
  // Observe actual message-store calls and callbacks. Do not change
  // their results, schedule, key, transaction mode or exception path.
  for (const name of ["add","put"]) {
    const write = IDBObjectStore.prototype[name];
    IDBObjectStore.prototype[name] = function(...args) {
      const request = write.apply(this,args);
      if (this.name === "messages" && args[0]?.source === "letter") {
        step("letter_write");
        request.addEventListener("success",() => step("letter_write_ok"),{once:true});
        this.transaction.addEventListener("complete",() => step("letter_tx_commit"),{once:true});
        this.transaction.addEventListener("abort",() => step("letter_tx_abort"),{once:true});
      }
      return request;
    };
  }
  const originalFetch = window.fetch.bind(window);
  const indicator = document.getElementById("qa-open");
  indicator.hidden = cold;
  indicator.onclick = () => window.SnowNative.postMessage(JSON.stringify({v:1,id:135700,op:"phoneOptions",args:{}}));
  const status = text => { indicator.textContent = "离线验证 · " + text; };
  const boot = () => navigator.onLine && navigator.locks && window.crypto.subtle;
  const read = request => new Promise((ok, no) => {
    request.onsuccess = () => ok(request.result);
    request.onerror = no;
  });
  function committed(tx) {
    return new Promise((ok, no) => {
      tx.oncomplete = ok;
      tx.onabort = no;
    });
  }
  async function seed() {
    if (localStorage.getItem("qa-prepared") === "1") return;
    if (cold) throw Error("not bootstrapped");
    // Initial checks must survive a slow cold boot of a software renderer.
    const at = Date.now() + 12 * 60000;
    for (const db of fixture.databases) {
      const opening = indexedDB.open(db.name, db.version);
      opening.onupgradeneeded = () => {
        for (const table of db.stores) {
          const store = opening.result.createObjectStore(table.name, {keyPath:table.keyPath,autoIncrement:table.autoIncrement});
          for (const index of table.indexes) store.createIndex(index.key,index.keyPath,index);
          if (fixture.hosted && table.name === "app_state" && db.stores.some(s=>s.name==="messages"))
            store.put({key:"letters_visit_v1",nextAt:at});
          for (const [n,row] of table.rows.entries()) {
            if (table.name === "app_state" && row.key === "letters_visit_v1") {
              if (fixture.hosted) continue;
              row.nextAt = at;
              row.phone.at = at;
            }
            if (table.keyPath == null) store.put(row,table.keys[n]);
            else store.put(row);
          }
        }
      };
      (await read(opening)).close();
    }
    for (const [key, value] of Object.entries(fixture.items)) localStorage.setItem(key,value);
    localStorage.setItem("qa-plan",fixture.reply.request_id);
    localStorage.setItem("qa-prepared","1");
  }
  const database = fixture.databases.find(db => db.stores.some(t => t.name === "messages"));
  const db = async () => await read(indexedDB.open(database.name));
  if (!cold) {
    const delay = document.createElement("button");
    delay.style.cssText = indicator.style.cssText + ";left:auto;right:8px;top:104px";
    delay.textContent = "改为 120 秒";
    const longer = delay.cloneNode(false);
    longer.style.top = "166px";
    longer.textContent = "改为 6 分钟";
    const setDue = async seconds => {
      if (localStorage.getItem("qa-processed") || delay.disabled) return;
      if (fixture.hosted && !authorized()) { step("need_consent"); return; }
      delay.disabled = true;
      const storage = await db();
      const tx = storage.transaction("app_state","readwrite"), done = committed(tx);
      const table = tx.objectStore("app_state");
      const row = await read(table.get("letters_visit_v1"));
      if (!row?.phone || row.nextAt < Date.now()+8000) {
        step("plan_unavailable"); delay.disabled = false; storage.close(); return;
      }
      row.nextAt = row.phone.at = Date.now() + seconds * 1000;
      table.put(row);
      await done;
      storage.close();
      localStorage.setItem("qa-plan",row.phone.planId);
      window.dispatchEvent(new CustomEvent("snow:phone-sync",{detail:{tracking:false}}));
      log(seconds === 120 ? "two_minutes" : "six_minutes");
      delay.remove();
      longer.remove();
    };
    delay.onclick = () => setDue(120);
    longer.onclick = () => setDue(360);
    document.body.append(delay,longer);
    const slow = document.createElement("button");
    slow.style.cssText = indicator.style.cssText + ";top:104px";
    slow.textContent = "回复延迟85秒";
    slow.onclick = () => {
      if (localStorage.getItem("qa-processed")) return;
      localStorage.setItem("qa-slow","1");
      step("slow_enabled");
      slow.remove();
    };
    document.body.append(slow);
    const hold = document.createElement("button");
    hold.style.cssText = indicator.style.cssText + ";top:166px";
    hold.textContent = "归还时持锁 10 秒";
    hold.onclick = () => {
      localStorage.setItem("qa-lock-wait","1");
      step("hold_enabled");
      hold.remove();
    };
    document.body.append(hold);
  }
  const check = async detail => {
    const storage = await db();
    const tx = storage.transaction(["messages","app_state"]);
    const done = committed(tx);
    const row = await read(tx.objectStore("messages").get(detail.id));
    const rec = row && await read(tx.objectStore("app_state").get("letter_request_v1:" + row.requestId));
    await done;
    log(row?.source === "letter" && row.status === "sent" && row.characterId === detail.room &&
      rec?.status === "completed" ? "readback_committed" : "readback_failed");
    storage.close();
  };
  addEventListener("error", () => log("error"));
  addEventListener("unhandledrejection", () => log("rejection"));
  addEventListener("snow:phone-letter-ready", () => log("ready"));
  addEventListener("snow:phone-letter-plan", ({detail:p}) => {
    status(p.at ? new Date(p.at).toLocaleTimeString() + " · 后台设置" : "暂无计划");
    if (fixture.hosted && p.planId && p.recoverable && !localStorage.getItem("qa-processed"))
      localStorage.setItem("qa-plan",p.planId);
    log(p.at ? "plan" : "withdraw");
  });
  addEventListener("snow:phone-letter-request", () => {
    log("request");
    queueMicrotask(() => step("microtask"));
  });
  addEventListener("snow:phone-letter-result", () => log("result"));
  addEventListener("snow:device-event", ({detail}) => {
    if (detail?.type === "read") step("read_receipt");
    if (detail?.type === "message") {
      log("message");
      void check(detail);
    }
  });
  const json = (data, status=200) => new Response(JSON.stringify(data), {status,
    headers:{"Content-Type":"application/json", "Cache-Control":"private, no-store"}});
  // A disposable, synthetic server simulator. Retain a timestamp only, never
  // a token, API key or account credential. Only foreground UI can grant.
  let challenge = "";
  const hostPath = "/public/v2/letters/hosted";
  const account = fixture["/public/v2/account"];
  const authorized = () => Number(localStorage.getItem("qa-host-at")) > Date.now();
  function managed(path,method,init,input) {
    if (!fixture.hosted) return json({},403);
    const headers = new Headers(init.headers || input.headers);
    if (init.redirect !== "error" || init.cache !== "no-store" ||
        headers.get("X-Snow-Record-Session") !== account.session_id ||
        headers.get("X-Snow-Phone-Letters") !== "1") {
      step("host_invalid_policy");
      return json({},403);
    }
    if (method === "POST" && cold) {
      step("host_forbidden_write");
      return json({},403);
    }
    if (method === "POST" && path === hostPath + "/revoke") {
      localStorage.removeItem("qa-host-at");
      challenge = "";
      step("host_revoked");
      return json({enabled:false});
    }
    if (path !== hostPath) return json({},403);
    const line = account.line;
    if (method === "POST") {
      const body = JSON.parse(init.body || "{}");
      if (document.hidden || !challenge || body.nonce !== challenge || body.credential !== line.credential ||
          body.accepted_cost_notice !== true || body.notice_version !== "phone-letter-cost-1" ||
          body.provider !== line.provider || body.model !== line.model || body.reasoning_effort !== null ||
          body.duration !== "2h" || authorized()) {
        step("host_denied");
        return json({},403);
      }
      challenge = "";
      localStorage.setItem("qa-host-at",String(Math.min(Date.now()+7200000,line.expires_ms)));
      step("host_granted");
    } else if (method === "GET") {
      step(cold ? "worker_status" : "live_status");
    } else return json({},403);
    if (!authorized()) {
      challenge = crypto.randomUUID();
      return json({enabled:false,nonce:challenge});
    }
    const expires_ms = Number(localStorage.getItem("qa-host-at"));
    return json({enabled:true, binding:expires_ms.toString(16).padStart(64,"0"),
      expires_ms, provider:line.provider, model:line.model, reasoning_effort:null,
      model_session_id:"00000000-0000-4000-8000-000000000001",consent_token:"synthetic-memory"});
  }
  window.fetch = async function(input, init={}) {
    const url = new URL(input.url || input,location.href);
    const path = url.pathname;
    const method = init.method || input.method || "GET";
    if (url.origin !== location.origin) return json({},403);
    if (!path.startsWith("/public/")) return originalFetch(input, init);
    if (path.startsWith(hostPath)) return managed(path,method,init,input);
    if (method === "GET" && Object.hasOwn(fixture,path)) return json(fixture[path]);
    if (method === "GET" && path === "/public/v2/proactive/schedule") {
      log("schedule");
      return json({wait_seconds:0,remaining:1,recent:[]});
    }
    if (method === "POST" && path === "/public/v2/letters") {
      const request = JSON.parse(init.body || await input.clone().text());
      if (fixture.hosted && (!authorized() || init.redirect !== "error" ||
          new Headers(init.headers).get("X-Snow-Phone-Letters") !== "1")) {
        step("host_letter_denied"); return json({},403);
      }
      if (!localStorage.getItem("qa-processed") && request.request_id === localStorage.getItem("qa-plan")) {
        localStorage.setItem("qa-processed","1");
        log("synthetic_once");
        if (localStorage.getItem("qa-slow") === "1") {
          step("response_wait");
          await new Promise(resolve => setTimeout(resolve,85000));
          step("response_ready");
        }
        const reply = structuredClone(fixture.reply);
        reply.request_id = request.request_id;
        reply.character_id = request.character_id;
        reply.content_blocks = [1,2,3].map(i => ({type:"message",text:"第" + i + "段"}));
        return json(reply);
      }
      log("unexpected_attempt");
    }
    log("denied_other_api");
    return json({detail:{code:"unavailable"}},403);
  };
  status("准备中");
  if (!cold && document.querySelector("meta[name=qa-slow-start][content=yes]")) {
    if (document.readyState!=="complete") await new Promise(ok=>window.addEventListener("load",ok,{once:true}));
    // Let the separate, real marker callback arrive before the module's
    // ready signal in this test only. Do not change site scripts or Date.
    await new Promise(ok=>setTimeout(ok,36000));
  }
  try {
    await seed();
    seeding = false;
    log(cold ? "cold" : "live");
    if (!boot()) { log("offline"); status("系统未就绪"); return; }
    await import("__LOCAL_APP__");
    log("imported");
  } catch { log("failed"); status("载入失败"); }
})();
