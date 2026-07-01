"""
core/messenger_template.py — красивый дефолтный шаблон мессенджера.

Возвращает список файлов (static-html PWA): тёмная тема, список чатов, лента
сообщений, поле ввода, аватары, данные в localStorage. Работает без бэкенда,
открывается сразу, идеально деплоится на GitHub Pages.
"""


def messenger_files(title: str = "Среда Messenger") -> list[dict]:
    index_html = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"/>
<title>__TITLE__</title>
<link rel="stylesheet" href="style.css"/>
</head>
<body>
<div class="app">
  <aside class="sidebar">
    <div class="brand"><span class="logo">◐</span><b>__TITLE__</b></div>
    <div class="search"><input id="search" placeholder="Поиск…"/></div>
    <div class="chats" id="chats"></div>
    <button class="new-chat" id="newChat">+ Новый чат</button>
  </aside>
  <main class="room">
    <header class="room-head" id="roomHead">
      <div class="ava" id="headAva">A</div>
      <div><div class="room-name" id="roomName">Выбери чат</div>
           <div class="room-status" id="roomStatus">в сети</div></div>
    </header>
    <div class="messages" id="messages"></div>
    <form class="composer" id="composer">
      <input id="input" placeholder="Сообщение…" autocomplete="off"/>
      <button type="submit" class="send">➤</button>
    </form>
  </main>
</div>
<script src="app.js"></script>
</body>
</html>
""".replace("__TITLE__", title)

    style_css = """:root{
  --bg:#0b0f17; --panel:#111725; --panel2:#0e1420; --line:rgba(120,200,255,.12);
  --txt:#e8eef7; --dim:#8aa0b8; --accent:#4dd2ff; --me:#2563eb; --them:#1b2433;
}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,Inter,system-ui,sans-serif;background:
  radial-gradient(1200px 600px at 80% -10%,rgba(77,210,255,.08),transparent),var(--bg);
  color:var(--txt);height:100vh;overflow:hidden}
.app{display:grid;grid-template-columns:320px 1fr;height:100vh}
.sidebar{background:var(--panel2);border-right:1px solid var(--line);display:flex;flex-direction:column}
.brand{display:flex;align-items:center;gap:10px;padding:18px 16px;font-size:17px;letter-spacing:.3px}
.brand .logo{color:var(--accent);font-size:22px;filter:drop-shadow(0 0 8px var(--accent))}
.search{padding:0 14px 12px}
.search input{width:100%;padding:10px 14px;border-radius:12px;border:1px solid var(--line);
  background:var(--panel);color:var(--txt);outline:none}
.chats{flex:1;overflow-y:auto;padding:4px 8px}
.chat{display:flex;gap:12px;align-items:center;padding:11px 12px;border-radius:14px;cursor:pointer;transition:.15s}
.chat:hover{background:var(--them)}
.chat.active{background:linear-gradient(90deg,rgba(77,210,255,.14),transparent);border:1px solid var(--line)}
.ava{width:44px;height:44px;border-radius:50%;display:grid;place-items:center;font-weight:700;flex-shrink:0;
  background:linear-gradient(135deg,#4dd2ff,#2563eb);color:#04131f}
.chat .meta{flex:1;min-width:0}
.chat .name{font-weight:600;font-size:14px}
.chat .last{color:var(--dim);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.new-chat{margin:12px;padding:12px;border:1px dashed var(--line);background:transparent;color:var(--accent);
  border-radius:12px;cursor:pointer;font-size:14px}
.room{display:flex;flex-direction:column;min-width:0}
.room-head{display:flex;gap:12px;align-items:center;padding:14px 20px;border-bottom:1px solid var(--line);
  background:var(--panel2)}
.room-name{font-weight:600}.room-status{font-size:12px;color:var(--accent)}
.messages{flex:1;overflow-y:auto;padding:22px;display:flex;flex-direction:column;gap:10px}
.bubble{max-width:62%;padding:10px 14px;border-radius:18px;font-size:14.5px;line-height:1.45;
  animation:in .2s ease}
.bubble.them{background:var(--them);border-bottom-left-radius:6px;align-self:flex-start}
.bubble.me{background:linear-gradient(135deg,#2563eb,#4dd2ff);color:#04131f;
  border-bottom-right-radius:6px;align-self:flex-end}
.bubble .t{display:block;font-size:10px;opacity:.6;margin-top:4px;text-align:right}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.composer{display:flex;gap:10px;padding:16px 20px;border-top:1px solid var(--line);background:var(--panel2)}
.composer input{flex:1;padding:13px 16px;border-radius:14px;border:1px solid var(--line);
  background:var(--panel);color:var(--txt);outline:none;font-size:14.5px}
.send{width:48px;border:none;border-radius:14px;background:linear-gradient(135deg,#4dd2ff,#2563eb);
  color:#04131f;font-size:18px;cursor:pointer}
@media(max-width:760px){.app{grid-template-columns:1fr}.sidebar{display:none}}
"""

    app_js = """const $=s=>document.querySelector(s);
const DB_KEY='sreda_messenger_v1';
const seed={chats:[
  {id:1,name:'Среда',avatar:'С',msgs:[{me:false,text:'Привет, Влад! Я Среда. Этот мессенджер собрала я сама 😎',t:'09:00'}]},
  {id:2,name:'Команда',avatar:'К',msgs:[{me:false,text:'Деплой прошёл, всё зелёное.',t:'08:40'}]},
  {id:3,name:'Заметки',avatar:'★',msgs:[{me:true,text:'Не забыть: бесплатный мозг работает.',t:'вчера'}]},
]};
let db=JSON.parse(localStorage.getItem(DB_KEY)||'null')||seed;
let active=db.chats[0].id;
function save(){localStorage.setItem(DB_KEY,JSON.stringify(db));}
function now(){return new Date().toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});}
function renderChats(q=''){
  const box=$('#chats');box.innerHTML='';
  db.chats.filter(c=>c.name.toLowerCase().includes(q.toLowerCase())).forEach(c=>{
    const last=c.msgs[c.msgs.length-1];
    const el=document.createElement('div');
    el.className='chat'+(c.id===active?' active':'');
    el.innerHTML=`<div class="ava">${c.avatar}</div><div class="meta">
      <div class="name">${c.name}</div><div class="last">${last?last.text:''}</div></div>`;
    el.onclick=()=>{active=c.id;render();};
    box.appendChild(el);
  });
}
function renderRoom(){
  const c=db.chats.find(x=>x.id===active);if(!c)return;
  $('#roomName').textContent=c.name;$('#headAva').textContent=c.avatar;
  const m=$('#messages');m.innerHTML='';
  c.msgs.forEach(msg=>{
    const b=document.createElement('div');
    b.className='bubble '+(msg.me?'me':'them');
    b.innerHTML=msg.text.replace(/[<&>]/g,ch=>({'<':'&lt;','>':'&gt;','&':'&amp;'}[ch]))+
      `<span class="t">${msg.t}</span>`;
    m.appendChild(b);
  });
  m.scrollTop=m.scrollHeight;
}
function render(){renderChats($('#search').value);renderRoom();}
$('#composer').addEventListener('submit',e=>{
  e.preventDefault();const inp=$('#input');const txt=inp.value.trim();if(!txt)return;
  const c=db.chats.find(x=>x.id===active);
  c.msgs.push({me:true,text:txt,t:now()});inp.value='';save();render();
  setTimeout(()=>{c.msgs.push({me:false,text:'Принято: «'+txt+'»',t:now()});save();render();},700);
});
$('#search').addEventListener('input',()=>renderChats($('#search').value));
$('#newChat').addEventListener('click',()=>{
  const name=prompt('Имя чата?');if(!name)return;
  const id=Date.now();db.chats.unshift({id,name,avatar:name[0].toUpperCase(),msgs:[]});
  active=id;save();render();
});
render();
if('serviceWorker'in navigator){/* PWA-ready */}
"""

    manifest = """{
  "name": "__TITLE__",
  "short_name": "Messenger",
  "start_url": "./",
  "display": "standalone",
  "background_color": "#0b0f17",
  "theme_color": "#0b0f17"
}
""".replace("__TITLE__", title)

    readme = f"# {title}\n\nМессенджер, собранный Средой автоматически.\n\nСтек: статический HTML/CSS/JS (без сборки). Открывается сразу, данные в localStorage.\n\nЗапуск локально: `python -m http.server` в этой папке.\n"

    return [
        {"path": "index.html", "content": index_html},
        {"path": "style.css", "content": style_css},
        {"path": "app.js", "content": app_js},
        {"path": "manifest.json", "content": manifest},
        {"path": "README.md", "content": readme},
    ]
