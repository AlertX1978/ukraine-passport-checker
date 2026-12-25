"use strict";
const $ = id => document.getElementById(id);
const fields = $("form").elements;
const text = (id, value) => { $(id).textContent = value; };
const display = (id, visible) => { $(id).hidden = !visible; };
const dateTime = value => new Date(value).toLocaleString("en-GB", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"
});
const titles = {
  "заявку подано": "Application submitted",
  "заяву подано": "Application submitted",
  "дані відправлено на перевірку": "Sent for verification",
  "дані відправлено на персоналізацію": "Sent for personalization",
  "документ виготовлено": "Passport produced",
  "документ готовий": "Document ready",
  "документ видано": "Passport issued",
  "документ прибув до зду": "Arrived at the diplomatic mission"
};
const english = status => titles[status.toLowerCase().replace(/\.$/, "")] || status;
const duration = seconds => seconds % 3600 === 0 ? seconds / 3600 + " hr"
  : seconds % 60 === 0 ? seconds / 60 + " min" : seconds + " sec";

let state, pollTimer, toastTimer, stopped = false, generation = 0;
let selectedRef, pasteRef, settingsRef, lastTimeline;
async function api(path, data) {
  const response = await fetch("/api/" + path, data === undefined ? {} : {
    method: "POST",
    headers: {"X-Tracker":"1", "Content-Type":"application/json"},
    body: JSON.stringify(data)
  });
  if (response.status === 403) throw new Error("Open the tracker again from the Windows app.");
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "The local tracker could not complete this request.");
  return value;
}

function notify(message) {
  clearTimeout(toastTimer);
  text("toast",message);
  display("toast",true);
  toastTimer = setTimeout(() => display("toast",false),5000);
}

function historyRows(rows) {
  display("empty", !rows.length);
  $("timeline").replaceChildren();
  for (const [status,date] of rows) {
    const li = document.createElement("li");
    const title = document.createElement("strong");
    title.textContent = english(status);
    li.append(title);
    if (english(status) !== status) {
      const original = document.createElement("p");
      original.lang = "uk";
      original.textContent = status;
      li.append(original);
    }
    const time = document.createElement("time");
    time.textContent = date;
    li.append(time);
    $("timeline").append(li);
  }
}

function selectedPassport() {
  const list = state.passports;
  return list.find(item => item.ref === selectedRef) || list[0];
}
function renderPassports(list, active) {
  const container = $("passportList");
  container.hidden = list.length < 2;
  if (container.hidden) return;
  if (container.childElementCount !== list.length) {
    container.replaceChildren();
    for (const _ of list) {
      const option = document.createElement("button");
      option.append(document.createElement("strong"),document.createElement("small"));
      container.append(option);
    }
  }
  list.forEach((item,index)=>{
    const button = container.children[index];
    const current = state.busy && active === index;
    const queued = state.busy && active < index;
    const problem = item.error || item.outcome.includes("failed");
    const flag = current ? "Checking" : queued ? "Waiting" : item.error ? (item.attempt ? "Check failed" : "Skipped") :
      problem ? "Alert failed" : item.history.source === "pasted" ? "Pasted" :
      item.outcome.startsWith("Status changed") && state.settings.in_app ? "Changed" :
      item.outcome ? "Checked" : item.history.checked ? "Saved" : "No checks";
    button.classList.toggle("issue", !current && !queued && !!problem);
    button.classList.toggle("checking", current);
    button.setAttribute("aria-pressed", String(item.ref === selectedRef));
    button.firstElementChild.textContent = item.name ? "#"+(index+1)+"  "+item.name : "Tracker #"+(index+1);
    button.lastElementChild.textContent = "•••••"+item.code_tail+"  ·  "+flag;
    button.onclick = () => {selectedRef = item.ref; render(state);};
  });
}
function queueResult(list) {
  const completed = list.filter(p => !p.error && p.outcome).length;
  const sent = list.filter(p => p.outcome.includes("Telegram sent")).length;
  const failed = list.filter(p => p.outcome.includes("failed")).length;
  const details = [completed+" of "+list.length+" checks succeeded"];
  if (sent) details.push("Telegram sent for "+sent);
  if (failed) details.push("Alerts failed for "+failed);
  return details.join(" · ");
}
function render(value, manual = false) {
  const previous = state;
  state = value;
  const {settings:s,busy,next_check} = state;
  const list = state.passports;
  const multi = list.length > 1;
  const active = state.active_index ?? 0;
  const profile = selectedPassport();
  selectedRef = profile.ref;
  const {name,code_tail:tail,history:h,error,attempt,outcome} = profile;
  const index = list.indexOf(profile);
  const checking = busy && index === active;
  const waiting = busy && index > active;
  const pending = checking || waiting;
  renderPassports(list, active);
  const rows = h.rows || [];
  display("blocked",false);
  display("dashboard",true);
  document.querySelectorAll("[data-settings]").forEach(el => el.disabled = busy);
  text("title", name ? name + "’s passport" : multi ? "Tracker #"+(index+1) : "Passport renewal");
  text("tracking", tail ? "Tracking no. •••••" + tail : "No tracking number");
  const action = $("check");
  action.disabled = busy;
  $("stop").disabled = busy;
  action.querySelector("span").textContent = busy ?
    (multi ? "Checking "+(active+1)+" of "+list.length : "Checking…") :
    multi ? "Check all" : tail ? "Check now" : "Set up tracking";
  action.classList.toggle("spinning", busy);
  const latest = rows[0]?.[0];
  const checkFailed = !pending && !!error;
  const current = !pending && !error && attempt && outcome;
  text("sourceLabel", !latest ? "Passport renewal" : h.source === "pasted" ? "Pasted status" :
       current ? "Current status" : "Last confirmed status");
  text("status", latest ? english(latest) : !tail ? "Set up your tracker" :
       checking ? "Checking passport status…" : waiting ? "Waiting to check" :
       error ? "Status unavailable" : "Ready for the first check");
  text("original", latest ? (english(latest) === latest ? rows[0][1] : latest) :
       !tail ? "Add the seven digits from your consulate receipt in Settings." :
       checking ? "Waiting for the Ukrainian Ministry of Foreign Affairs." :
       waiting ? "The tracker checks one passport at a time." :
       error ? "The official site did not return a passport status." :
       "Check your renewal with the Ukrainian Ministry of Foreign Affairs.");
  $("paste").disabled = $("pasteAfterFailure").disabled = busy || !tail;
  display("paste", !checkFailed);
  text("last", h.checked ? (h.source === "pasted" ? "Pasted timeline  ·  " : "Last successful check  ·  ")+dateTime(h.checked) :
       checkFailed ? "No successful checks yet" :
       attempt ? "Last attempt  ·  "+dateTime(attempt) : "No checks yet");
  text("interval", s.automatic ? "Every "+duration(s.check_interval_seconds) : "Off");
  text("schedule", !s.automatic ? "Manual checks only" : busy ? "Checking now" :
       next_check ? "Next check "+dateTime(next_check) : "");
  for (const [id,enabled] of [["inApp",s.in_app],["email",s.email.enabled],["telegram",s.telegram.enabled]]) {
    text(id,enabled?"On":"Off");
    $(id).classList.toggle("on", enabled);
  }
  text("version", "v"+state.version);
  const failed = outcome.includes("failed");
  const changed = outcome.startsWith("Status changed");
  const note = pending ? "" : error || (failed || (changed && s.in_app) ? outcome : "");
  if (busy || note) display("toast",false);
  text("notice",note);
  text("failedAttempt", checkFailed && attempt ? "Check failed  ·  "+dateTime(attempt) : "");
  display("failedAttempt", checkFailed && attempt);
  display("recovery", checkFailed && tail);
  $("feedback").classList.toggle("warning", checkFailed || failed);
  display("feedback",!!note);
  if ((manual || previous?.busy) && !busy) {
    if (multi) notify(queueResult(list));
    else if (!note && outcome && !changed) {
      const detail = outcome.startsWith("First check") ? "First check complete" : "No change";
      notify(outcome.includes("Telegram sent") ? detail+" · Telegram sent" : detail);
    }
  }
  const timeline = JSON.stringify([selectedRef,rows]);
  if (timeline !== lastTimeline) {
    historyRows(rows);
    $("timeline").scrollTop = 0;
    lastTimeline = timeline;
  }
}

function schedulePoll() {
  clearTimeout(pollTimer);
  if (!stopped) pollTimer = setTimeout(refresh, state?.busy ? 700 : 6000);
}
async function refresh() {
  const current = generation;
  try {
    const value = await api("state");
    if (current === generation && !stopped) render(value);
  } catch (e) {
    if (!stopped && current === generation) unavailable("Dashboard offline", e.message);
  }
  schedulePoll();
}
function unavailable(title, detail) {
  display("dashboard",false);
  display("blocked",true);
  $("blocked").querySelector("h2").textContent = title;
  $("blocked").querySelector("p").textContent = detail;
  document.querySelectorAll("[data-settings]").forEach(el => el.disabled = true);
}
$("check").onclick = async () => {
  if (!state.settings.code_tail) return openSettings("tracking");
  $("check").disabled=true;
  generation++;
  try { render(await api("check",{}), true); }
  catch (e) { notify(e.message); $("check").disabled=false; }
  schedulePoll();
};

function switchTab(tab) {
  display("trackingTab",tab==="tracking");
  display("notificationsTab",tab==="notifications");
  document.querySelectorAll("[data-tab]").forEach(el => el.setAttribute("aria-pressed",String(el.dataset.tab===tab)));
}
$("paste").onclick=$("pasteAfterFailure").onclick=()=>{
  const profile = selectedPassport();
  const list = state.passports;
  pasteRef = profile.ref;
  const label = list.length > 1 ? "Tracker #"+(list.indexOf(profile)+1) : "the number";
  text("tail",label+" ending in "+profile.code_tail);
  display("pasteError",false);
  $("pasteDialog").showModal();
};
$("pasteDialog").onclose=()=>{$("rows").value="";};
$("saveRows").onclick=async ()=>{
  $("saveRows").disabled=true;
  generation++;
  try {
    render(await api("paste",{text:$("rows").value,ref:pasteRef}));
    $("pasteDialog").close();
    notify("Pasted timeline saved.");
  } catch(e) {display("pasteError",true); text("pasteError",e.message);}
  finally {$("saveRows").disabled=false; schedulePoll();}
};
function toggleChannels() {
  for (const [key,id] of [["email_enabled","mailFields"],["telegram_enabled","botFields"]]) {
    display(id,fields[key].checked);
    $(id).querySelectorAll("input").forEach(input => input.disabled = !fields[key].checked);
  }
}
function numberRows() {
  Array.from($("additionalPassports").children).forEach((row,i)=>{
    const number = i+2;
    row.querySelector("h3").textContent = "Tracker #"+number;
    row.querySelector("button").setAttribute("aria-label","Remove tracker #"+number);
  });
}
function addPassport(item = {}) {
  const row = $("extraPassport").content.firstElementChild.cloneNode(true);
  if (item.ref) row.dataset.ref = item.ref;
  row.querySelector(".extra-name").value = item.name || "";
  const code = row.querySelector(".extra-code");
  code.value = item.passport_code || "";
  code.placeholder = item.code_tail ? "•••••"+item.code_tail : "7 digits";
  row.querySelector("button").onclick = () => {
    row.remove();
    numberRows();
    display("formError",false);
    $("addPassport").focus();
  };
  $("additionalPassports").append(row);
  return row;
}
$("addPassport").onclick = () => {
  const row = addPassport();
  numberRows();
  row.querySelector(".extra-name").focus();
  row.scrollIntoView({block:"nearest"});
};
function fill(s) {
  fields.name.value=s.name || "";
  fields.passport_code.value=s.passport_code || "";
  fields.passport_code.placeholder=s.code_tail?"•••••"+s.code_tail:"7 digits";
  $("additionalPassports").replaceChildren();
  (s.additional_passports || []).forEach(addPassport);
  numberRows();
  fields.minutes.value=(s.check_interval_seconds ?? 1800)/60;
  fields.timeout.value=s.timeout ?? 30;
  fields.automatic.checked=s.automatic===true;
  fields.visible.checked=s.visible!==false;
  fields.in_app.checked=s.in_app!==false;
  fields.email_enabled.checked=s.email?.enabled===true;
  fields.telegram_enabled.checked=s.telegram?.enabled===true;
  for (const key of ["sender","recipient","username","password","smtp_server","smtp_port"]) {
    fields[key].value=s.email?.[key] ?? ({smtp_server:"smtp.gmail.com",smtp_port:587}[key] || "");
  }
  fields.chat_id.value=s.telegram?.chat_id || "";
  fields.bot_token.value=s.telegram?.bot_token || "";
  fields.bot_token.placeholder=s.telegram?.saved?"Saved · leave blank to keep":"Bot token";
  fields.password.placeholder=s.email?.saved?"Saved · leave blank to keep":"App password";
  toggleChannels();
}
function openSettings(tab) {
  if (!state || state.busy || stopped) return;
  settingsRef = state.passports[0].ref;
  fill(state.settings);
  switchTab(tab);
  display("formError",false);
  $("settings").showModal();
}
document.querySelectorAll("[data-tab]").forEach(el=>el.onclick=()=>switchTab(el.dataset.tab));
document.querySelectorAll("[data-settings]").forEach(el=>el.onclick=()=>openSettings(el.dataset.settings));
document.querySelectorAll("[data-close]").forEach(el=>el.onclick=()=>el.closest("dialog").close());
$("settings").addEventListener("close", ()=>{
  $("form").reset();
  $("additionalPassports").replaceChildren();
});
fields.email_enabled.onchange=fields.telegram_enabled.onchange=toggleChannels;
function problem(message) {
  display("formError",true);
  text("formError",message);
}
$("form").addEventListener("input",()=>display("formError",false));
$("import").onclick=()=>$("file").click();
$("file").onchange=async e=>{
  const file=e.target.files[0];
  if (!file) return;
  try {
    const data = JSON.parse((await file.text()).replace(/^\uFEFF/,""));
    const validCode = item => typeof item?.passport_code==="string" && /^[0-9]{7}$/.test(item.passport_code);
    const extra = data.additional_passports ?? [];
    if (!validCode(data) || !Array.isArray(extra) || !extra.every(validCode)) throw new Error();
    // Imports never enable a network action silently.
    fill({...data,additional_passports:extra.map(({name,passport_code})=>({name,passport_code})),
          automatic:false,email:{...data.email,enabled:false},telegram:{...data.telegram,enabled:false}});
    display("formError",false);
    notify("Review both tabs before saving. Automatic checks and external alerts are off.");
  } catch {problem("Choose a JSON settings file with a seven-digit tracking number.");}
  e.target.value="";
};
$("form").addEventListener("invalid",e=>switchTab(e.target.closest("#trackingTab")?"tracking":"notifications"),true);
$("form").onsubmit=async e=>{
  e.preventDefault();
  const read=key=>fields[key].value.trim();
  const enabled=key=>fields[key].checked;
  const payload={
    name:read("name"), passport_code:read("passport_code"), ref:settingsRef,
    additional_passports:Array.from($("additionalPassports").children,row=>({
      ref:row.dataset.ref, name:row.querySelector(".extra-name").value.trim(),
      passport_code:row.querySelector(".extra-code").value.trim()
    })),
    timeout:read("timeout"),check_interval_seconds:Math.round(Number(read("minutes"))*60),
    automatic:enabled("automatic"),visible:enabled("visible"),in_app:enabled("in_app"),
    email:{enabled:enabled("email_enabled"),sender:read("sender"),recipient:read("recipient"),
      smtp_server:read("smtp_server"),smtp_port:read("smtp_port"),username:read("username"),password:read("password")},
    telegram:{enabled:enabled("telegram_enabled"),bot_token:read("bot_token"),chat_id:read("chat_id")}
  };
  $("save").disabled=true;
  generation++;
  try {
    render(await api("settings",payload));
    $("settings").close();
    notify("Settings saved on this PC.");
  } catch (e) {
    if (/tracking|passport|tracker|profile|seven digits|display name/i.test(e.message)) switchTab("tracking");
    problem(e.message);
  }
  finally { $("save").disabled=false; schedulePoll(); }
};

function message(title,detail,stop=false) {
  const box=$("message");
  box.querySelector("h2").textContent=title;
  box.querySelector("p").textContent=detail;
  box.querySelector("a").hidden=stop;
  display("confirmStop",stop);
  box.showModal();
}
$("update").onclick=async ()=>{
  $("update").disabled=true;
  text("update","Checking GitHub…");
  try {
    const {version}=await api("update",{});
    message(version?"Update available":"You’re up to date",version?
      "Download version "+version+" from GitHub. Stop the tracker before replacing the app.":
      "You have the latest release, v"+state.version+".");
  } catch(e) {message("Update check unavailable",e.message);}
  finally {$("update").disabled=false; text("update","Check for app updates");}
};
$("stop").onclick=()=>message("Stop the tracker?","This stops automatic checks and the local dashboard. Open the app to start again.",true);
$("confirmStop").onclick=async ()=>{
  try {
    await api("stop",{});
    stopped=true;
    clearTimeout(pollTimer);
    $("message").close();
    unavailable("Tracker stopped","You can close this tab. Open the app to restart the dashboard.");
  } catch(e) {notify(e.message);}
};
async function init(){
  const ticket=location.hash.slice(1);
  if (ticket) {
    history.replaceState(null,"",location.pathname);
    try {await api("session",{ticket});}
    catch(e) {unavailable("Open the Windows app",e.message);return;}
  }
  await refresh();
}
init();
