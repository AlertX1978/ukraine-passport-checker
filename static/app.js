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

function render(value) {
  const previous = state;
  state = value;
  const {settings:s,history:h,error,busy,attempt,next_check,outcome} = state;
  const rows = h.rows || [];
  display("blocked",false);
  display("dashboard",true);
  document.querySelectorAll("[data-settings]").forEach(el => el.disabled = busy);
  text("title", s.name ? s.name + "’s passport" : "Passport renewal");
  text("tracking", s.code_tail ? "Tracking no. •••••" + s.code_tail : "No tracking number");
  const action = $("check");
  action.disabled = busy;
  $("stop").disabled = busy;
  action.querySelector("span").textContent = busy ? "Checking…" : s.code_tail ? "Check now" : "Set up tracking";
  action.classList.toggle("spinning", busy);
  const latest = rows[0]?.[0];
  text("status", latest ? english(latest) : !s.code_tail ? "Set up your tracker" :
       busy ? "Checking passport status…" : error ? "Status unavailable" : "Ready for the first check");
  text("original", latest ? (english(latest) === latest ? rows[0][1] : latest) :
       !s.code_tail ? "Add the seven digits from your consulate receipt in Settings." :
       busy ? "Waiting for the Ukrainian Ministry of Foreign Affairs." :
       error ? "The official site did not return a passport status." :
       "Check your renewal with the Ukrainian Ministry of Foreign Affairs.");
  $("paste").disabled = busy || !s.code_tail;
  text("last", h.checked ? (h.source === "pasted" ? "Pasted timeline  ·  " : "Last successful check  ·  ")+dateTime(h.checked) :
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
  const note = error || (failed || (changed && s.in_app) ? outcome : "");
  if (busy || note) display("toast",false);
  text("notice",note);
  $("notice").classList.toggle("warning", !!error || failed);
  display("notice",!!note);
  if (previous?.busy && !busy && !note && outcome && !changed) notify(outcome==="First check"?"First check complete":"Check complete. No change.");
  if (!previous || previous.history.checked !== h.checked || JSON.stringify(previous.history.rows)!==JSON.stringify(h.rows)) historyRows(rows);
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
  try { render(await api("check",{})); }
  catch (e) { notify(e.message); $("check").disabled=false; }
  schedulePoll();
};

function switchTab(tab) {
  display("trackingTab",tab==="tracking");
  display("notificationsTab",tab==="notifications");
  document.querySelectorAll("[data-tab]").forEach(el => el.setAttribute("aria-pressed",String(el.dataset.tab===tab)));
}
$("paste").onclick=()=>{
  text("tail",state.settings.code_tail);
  display("pasteError",false);
  $("pasteDialog").showModal();
};
$("pasteDialog").onclose=()=>{$("rows").value="";};
$("saveRows").onclick=async ()=>{
  $("saveRows").disabled=true;
  generation++;
  try {
    render(await api("paste",{text:$("rows").value}));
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
function fill(s) {
  fields.name.value=s.name || "";
  fields.passport_code.value=s.passport_code || "";
  fields.passport_code.placeholder=s.code_tail?"•••••"+s.code_tail:"7 digits";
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
  fill(state.settings);
  switchTab(tab);
  display("formError",false);
  $("settings").showModal();
}
document.querySelectorAll("[data-tab]").forEach(el=>el.onclick=()=>switchTab(el.dataset.tab));
document.querySelectorAll("[data-settings]").forEach(el=>el.onclick=()=>openSettings(el.dataset.settings));
document.querySelectorAll("[data-close]").forEach(el=>el.onclick=()=>el.closest("dialog").close());
$("settings").addEventListener("close", ()=>$("form").reset());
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
    if (!/^[0-9]{7}$/.test(data.passport_code)) throw new Error();
    // Imports never enable a network action silently.
    fill({...data,automatic:false,email:{...data.email,enabled:false},telegram:{...data.telegram,enabled:false}});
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
    name:read("name"), passport_code:read("passport_code"),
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
  } catch (e) {problem(e.message);}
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
