const el = id => document.getElementById(id);
const form = el('form'), fields = form.elements;
let group = '', offset = 0, target = {}, key = crypto.randomUUID();

function element(kind, text, cls = '') {
  const node = document.createElement(kind);
  node.textContent = text;
  node.className = cls;
  return node;
}
function clearEditor() {
  target = {};
  key = crypto.randomUUID();
  el('base').hidden = el('base').disabled = false;
  fields.subject.disabled = fields.material.readOnly = fields.answer.required = false;
  el('title').textContent = '记录一道题';
  el('notice').textContent = el('original').textContent = '';
}
form.onreset = clearEditor;
form.oninput = () => { key = crypto.randomUUID(); };
function edit(row, retry) {
  form.reset();
  if (retry) {
    target.question_id = row.question_id;
    el('base').hidden = el('base').disabled = true;
    fields.answer.required = true;
    el('title').textContent = row.id ? '重新作答' : '补录原答';
    el('original').textContent = [row.material, row.question].filter(Boolean).join('\n');
  } else {
    target.group_id = row.group_id;
    target.subject = fields.subject.value = row.subject;
    fields.material.value = row.material;
    fields.subject.disabled = fields.material.readOnly = true;
    el('title').textContent = '同一材料下添加一问';
  }
  (retry ? fields.answer : fields.question).focus();
}
function card(row) {
  const a = element('article','');
  const status = row.outcome || '待补录';
  const score = row.score == null ? '' : ' · '+ row.score + '/' + row.total;
  const date = row.occurred_at ? new Date(row.occurred_at).toLocaleDateString() : '';
  a.append(element('span', row.subject+' · '+status+score,
    ['错误','部分正确'].includes(status) ? 'tag bad' : 'tag'),
    element('small','   '+date+'  '+row.source), element('b',row.question));
  if (row.answer) a.append(element('p', '原答　'+row.answer));
  if (row.reason) a.append(element('p', '失分原因　'+row.reason));
  if (row.material || row.solution) {
    const d = element('details','');
    d.append(element('summary','材料与参考答案'), element('p',row.material),
      element('p',row.solution || '暂无参考答案'));
    a.append(d);
  }
  const actions = element('div','','line');
  function add(text, click) {
    const b = element('button',text);
    b.onclick = click;
    actions.append(b);
  }
  add(row.id ? '重做' : '补录', () => edit(row,true));
  add('添加一问', () => edit(row,false));
  add('查看同组', () => { resetFilters(); group = row.group_id; load(); });
  a.append(actions);
  return a;
}
function resetFilters() {
  offset = 0; group = ''; el('filter').value = ''; el('mode').value = '全部';
}
let seq = 0;
async function load() {
  const id = ++seq;
  const q = new URLSearchParams({mode:el('mode').value,subject:el('filter').value,group_id:group,offset});
  const response = await fetch('/api/records?'+q);
  if (!response.ok) throw Error('读取失败，请刷新');
  const data = await response.json();
  if (seq !== id) return;
  if (!fields.subject.options.length) {
    data.subjects.forEach(s => {
      fields.subject.add(new Option(s,s)); el('filter').add(new Option(s,s));
    });
  }
  el('version').textContent = data.stage.toUpperCase()+' · '+data.version.slice(0,10);
  el('tip').textContent = data.stage==='prod' ? '正式环境 · 仅供本人使用' : '体验环境 · 仅使用虚构题目和作答';
  el('list').replaceChildren(...data.rows.map(card));
  el('empty').hidden = data.rows.length > 0;
  el('prev').hidden = offset===0;
  el('next').hidden = data.rows.length < 50;
  el('back').hidden = !group;
}
form.onsubmit = async event => {
  event.preventDefault();
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  try {
    const data = {...Object.fromEntries(new FormData(form)),...target,request_id:key};
    for (const k of ['score','total']) {
      if (data[k]==='') delete data[k]; else data[k]=Number(data[k]);
    }
    if (!data.answer.trim()) {
      if (data.reason || data.outcome!=='待判定' || data.score!=null || data.total!=null)
        throw Error('填写作答信息前请先输入原答');
      for (const k of ['answer','reason','outcome']) delete data[k];
    }
    const response = await fetch('/api/records',{method:'POST',headers:{
      'Content-Type':'application/json','X-Notebook':'1'},body:JSON.stringify(data)});
    if (!response.ok) throw Error((await response.json()).error || '保存失败');
    form.reset(); resetFilters();
    el('notice').textContent='已保存';
    await load();
  } catch (e) { el('notice').textContent=e.message; }
  finally { submit.disabled=false; }
};
el('prev').onclick=()=>{offset-=50;load();};
el('next').onclick=()=>{offset+=50;load();};
el('filter').onchange=el('mode').onchange=()=>{group='';offset=0;load();};
el('back').onclick=()=>{resetFilters();load();};
load().catch(e=>{el('notice').textContent=e.message;});
