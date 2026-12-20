const el = (id) => document.getElementById(id);
const form = el('form'),
  fields = form.elements;
let group = '',
  offset = 0,
  target = {},
  key = crypto.randomUUID();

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
form.oninput = () => {
  el('notice').textContent = '';
  key = crypto.randomUUID();
};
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
  const a = element('article', '');
  const status = row.outcome || '待补录';
  const score = row.score == null ? '' : ' · ' + row.score + '/' + row.total;
  const date = row.occurred_at ? new Date(row.occurred_at).toLocaleDateString() : '';
  a.append(
    element(
      'span',
      row.subject + ' · ' + status + score,
      ['错误', '部分正确'].includes(status) ? 'tag bad' : 'tag',
    ),
    element('small', '   ' + date + '  ' + row.source),
    element('b', row.question),
  );
  if (row.answer) a.append(element('p', '原答　' + row.answer));
  if (row.reason) a.append(element('p', '失分原因　' + row.reason));
  if (row.material || row.solution) {
    const d = element('details', '');
    d.append(
      element('summary', '材料与参考答案'),
      element('p', row.material),
      element('p', row.solution || '暂无参考答案'),
    );
    a.append(d);
  }
  const actions = element('div', '', 'line');
  function add(text, click) {
    const b = element('button', text);
    b.onclick = click;
    actions.append(b);
  }
  add(row.id ? '重做' : '补录', () => edit(row, true));
  add('添加一问', () => edit(row, false));
  add('查看同组', () => {
    resetFilters();
    group = row.group_id;
    load();
  });
  a.append(actions);
  if (row.has_image) {
    const img = element('img', '');
    img.src = '/image/' + row.question_id;
    img.alt = '题目图片';
    img.loading = 'lazy';
    a.append(img);
  }
  a.append(
    element(
      'p',
      '题 ' +
        row.question_id +
        (row.id ? ' · 作答 ' + row.id + ' · ' + row.help : '') +
        (row.pending_review ? ' · 待复核' : '') +
        ' · ' +
        { full: 'Agent 可读', private: '私有', stem: '仅共享题干' }[row.sharing],
      'sub',
    ),
  );
  if (row.outcome === '待判定')
    add('核对评分', () =>
      openPanel(
        '核对评分',
        text(row.question),
        text('原答　' + row.answer),
        text('参考　' + (row.solution || '暂无参考答案')),
        line(
          ...['正确', '部分正确', '错误'].map((outcome) =>
            button(outcome, async () => {
              await act('grade', { attempt_id: row.id, outcome });
              await finish();
            }),
          ),
        ),
      ),
    );
  if (row.id) add(row.pending_review ? '复核提案' : '诊断与复核', () => diagnose(row));
  add('关联练习', () => links(row));
  add('授权', () => sharing(row));
  const pending = row.points.some((p) => p.status === 'pending') || row.pending_revision;
  actions.append(button(pending ? '题目档案 · 待确认' : '题目档案', () => dossier(row)));
  if (row.feedback.length || row.points.length) {
    const count = row.points.filter((p) => p.status === 'accepted').length;
    a.append(text('反馈 ' + row.feedback.length + ' 条 · 已挂载 ' + count + ' 个考点', 'sub'));
  }
  return a;
}
function resetFilters() {
  for (const id of ['since', 'until', 'nodeFilter']) el(id).value = '';
  el('weak').value = '0';
  offset = 0;
  group = '';
  el('filter').value = '';
  el('mode').value = '全部';
}
let seq = 0;
async function load() {
  const id = ++seq;
  const q = new URLSearchParams({
    mode: el('mode').value,
    subject: el('filter').value,
    group_id: group,
    offset,
  });
  for (const id of ['weak', 'since', 'until']) q.set(id, el(id).value);
  if (el('nodeFilter').value) {
    q.set('node', el('nodeFilter').value);
    q.set('version', version());
  }
  const response = await fetch('/api/records?' + q);
  const data = await response.json();
  if (seq !== id) return;
  if (!response.ok) {
    el('list').replaceChildren();
    el('criteria').textContent = '';
    el('prev').hidden = el('next').hidden = true;
    el('empty').hidden = false;
    el('empty').textContent = data.error || '读取失败，请刷新';
    return;
  }
  el('grade8').hidden = data.stage !== 'demo';
  if (!fields.subject.options.length) {
    data.subjects.forEach((s) => {
      fields.subject.add(new Option(s, s));
      el('filter').add(new Option(s, s));
    });
  }
  el('version').textContent = data.stage.toUpperCase() + ' · ' + data.version.slice(0, 10);
  el('tip').textContent =
    data.stage === 'prod' ? '正式环境 · 仅供本人使用' : '体验环境 · 仅使用虚构题目和作答';
  el('criteria').textContent = [
    group ? '材料 ' + group : '',
    el('nodeFilter').value
      ? el('nodeFilter').selectedOptions[0].text + ' · ' + el('weak').selectedOptions[0].text
      : '',
    el('since').value,
    el('until').value,
  ]
    .filter(Boolean)
    .join('  /  ');
  el('list').replaceChildren(...data.rows.map(card));
  el('empty').hidden = data.rows.length > 0;
  if (!data.rows.length)
    el('empty').textContent = el('nodeFilter').value
      ? el('weak').value === '1'
        ? '0 条失分记录'
        : '0 条考点记录'
      : '没有符合条件的记录，试试录入一道题，或切换筛选条件。';
  el('prev').hidden = offset === 0;
  el('next').hidden = data.rows.length < 50;
  el('back').hidden = !group;
}
form.onsubmit = async (event) => {
  event.preventDefault();
  const submit = form.querySelector('[type=submit]');
  submit.disabled = true;
  try {
    const data = { ...Object.fromEntries(new FormData(form)), ...target, request_id: key };
    for (const k of ['score', 'total']) {
      if (data[k] === '') delete data[k];
      else data[k] = Number(data[k]);
    }
    if (!data.answer.trim()) {
      delete data.help;
      if (data.reason || data.outcome !== '待判定' || data.score != null || data.total != null)
        throw Error('填写作答信息前请先输入原答');
      for (const k of ['answer', 'reason', 'outcome']) delete data[k];
    }
    if (data.answer && el('when').value) data.occurred_at = new Date(el('when').value).toISOString();
    if (!target.question_id && el('picture').files.length) {
      data.image = await readImage(el('picture').files[0]);
    }
    const response = await fetch('/api/records', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Notebook': '1',
      },
      body: JSON.stringify(data),
    });
    if (!response.ok) throw Error((await response.json()).error || '保存失败');
    form.reset();
    resetFilters();
    el('notice').textContent = '已保存';
    await load();
  } catch (e) {
    el('notice').textContent = e.message;
  } finally {
    submit.disabled = false;
  }
};
el('prev').onclick = () => {
  offset -= 50;
  load();
};
el('next').onclick = () => {
  offset += 50;
  load();
};
el('filter').onchange = el('mode').onchange = () => {
  group = '';
  offset = 0;
  load();
};
el('back').onclick = () => {
  resetFilters();
  load();
};

// Graph, review and practice views use the same authenticated API as the local client.
const modal = el('modal'),
  panel = el('panel');
let graphs = [],
  points = [],
  drafts = [],
  page = 'notes',
  graphSeq = 0;
const version = () => Number(el('course').value);
const names = (ids) => ids.map((k) => points.find((p) => p.id === k)?.name || k).join('、');
const options = () => points.filter((n) => n.kind === 'point').map((n) => [n.id, n.name + ' · ' + n.id]);
const text = (s, cls = '') => element('p', s, cls);
const line = (...xs) => {
  const box = element('div', '', 'line');
  box.append(...xs);
  return box;
};
const showError = (e) => {
  el(modal.open ? 'modalError' : 'flash').textContent = e.message;
};
function button(label, fn, primary = false) {
  const b = element('button', label, primary ? 'primary' : '');
  b.onclick = async () => {
    b.disabled = true;
    el('flash').textContent = el('modalError').textContent = '';
    try {
      await fn();
    } catch (e) {
      showError(e);
    } finally {
      b.disabled = false;
    }
  };
  return b;
}
function field(label, input) {
  const l = element('label', label);
  l.append(input);
  return l;
}
function input(value = '', kind = 'text') {
  const i = element(kind === 'area' ? 'textarea' : 'input', '');
  if (kind !== 'area') i.type = kind;
  i.value = value;
  return i;
}
function select(items, chosen) {
  const s = element('select', '');
  for (const [id, name] of items) s.add(new Option(name, id));
  if (chosen !== undefined) s.value = chosen;
  return s;
}
function openPanel(title, ...children) {
  el('modalTitle').textContent = title;
  el('modalError').textContent = '';
  panel.replaceChildren(...children);
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
function errorIf(b, message) {
  if (b) throw Error(message);
}
function needGraph() {
  errorIf(!version(), '请先导入并发布一份知识图谱。');
}
async function post(url, data) {
  const res = await fetch('/api/' + url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Notebook': '1' },
    body: JSON.stringify(data),
  });
  const result = await res.json();
  errorIf(!res.ok, result.error || '操作未完成，请重试');
  return result;
}
const act = (op, args = {}) => post('learn', { op, args });
async function readQuestion(qid) {
  const res = await fetch('/api/records?question_id=' + Number(qid));
  const data = await res.json();
  errorIf(!data.rows?.length, '找不到该题');
  return data.rows[0];
}
async function finish() {
  modal.close();
  await load();
  if (page !== 'notes') await view(page);
}
async function dossier(row) {
  const question_id = row.question_id;
  const q = await act('question_detail', { question_id });
  const write = async (op, args) => {
    await act(op, args);
    await load();
    await dossier(row);
  };
  const section = (label, ...children) => {
    const box = element('section', '', 'soft');
    box.append(element('h3', label), ...children);
    return box;
  };
  const reporter = select(['家长', '学生', '老师', '其他'].map((x) => [x, x]));
  const fact = select(['不会做', '交白卷', '未提供原答', '有作答'].map((x) => [x, x]));
  const quote = input('', 'area');
  const course = graphs.find((g) => g.version === version() && g.subject === row.subject);
  const point = select([['', '暂不挂载'], ...(course ? options() : [])]);
  const feedback = section(
    '反馈与考点',
    text('反馈不会新增作答或改变熟练度。挂载考点后可按知识点回查。', 'sub'),
  );
  for (const f of q.feedback) {
    feedback.append(
      text(
        f.reporter + ' · ' + f.fact + ' · ' + new Date(f.reported_at).toLocaleString() + '\n' + f.quote,
      ),
    );
    feedback.append(
      f.checked_at
        ? text('已核实', 'sub')
        : button('标记反馈已核实', () => write('feedback_check', { feedback_id: f.feedback_id })),
    );
  }
  for (const p of q.points) {
    const courseName = graphs.find((g) => g.version === p.version)?.course;
    const label =
      p.version === version()
        ? names([p.node])
        : (await act('knowledge_search', { version: p.version, query: p.node })).nodes.find(
            (n) => n.id === p.node,
          )?.name;
    feedback.append(
      text(
        courseName +
          ' · V' +
          p.version +
          ' / ' +
          label +
          ' (' +
          p.node +
          ') · ' +
          p.source +
          ' · ' +
          { pending: '待复核', accepted: '已挂载', rejected: '已驳回' }[p.status],
      ),
    );
    if (p.status === 'pending') {
      const decide = (approve) => write('point_review', { point_id: p.point_id, approve });
      feedback.append(
        line(
          button('确认挂载', () => decide(true), true),
          button('驳回考点', () => decide(false)),
        ),
      );
    }
  }
  feedback.append(
    line(field('反馈人', reporter), field('反馈情况', fact)),
    field('反馈原话（仅挂点可留空）', quote),
    course ? field('候选考点 · ' + course.course, point) : text('切换到同学科课程后可挂载考点。', 'sub'),
    button('保存反馈或候选', () =>
      write('feedback_record', {
        request_id: crypto.randomUUID(),
        question_id,
        feedback: quote.value.trim()
          ? { reporter: reporter.value, fact: fact.value, quote: quote.value }
          : null,
        points: point.value
          ? [{ version: course.version, node: point.value, source: '网页手选' }]
          : null,
      }),
    ),
  );
  const file = input('', 'file');
  file.accept = 'image/jpeg,image/png';
  const label = input('题图');
  const files = section(
    '题图与原卷',
    text('每张图片单独授权。请先核对姓名与解答，撤回无法收回已读副本。', 'sub'),
  );
  for (const f of q.attachments) {
    const img = element('img', '');
    img.src = '/attachment/' + f.attachment_id;
    img.alt = f.label;
    img.loading = 'lazy';
    files.append(
      img,
      line(
        text(f.label + ' · #' + f.attachment_id + ' · ' + (f.shared ? 'Agent 可读' : '私有')),
        button(f.shared ? '撤回图片授权' : '授权读取此图', () => {
          if (f.shared || confirm('允许 Agent 读取这张图片的全部内容？'))
            return write('attachment_share', { attachment_id: f.attachment_id, allow: !f.shared });
        }),
      ),
    );
  }
  files.append(
    field('图片名称', label),
    field('选择图片（PNG 或 JPEG，最多 2 MB）', file),
    button('补充图片', async () => {
      errorIf(!file.files.length, '请先选择图片');
      await write('attachment_upload', {
        question_id,
        request_id: crypto.randomUUID(),
        label: label.value,
        image: await readImage(file.files[0]),
      });
    }),
  );
  const question = input(q.question, 'area'),
    reason = input();
  const revision = section(
    '题干修订 · 第 ' + q.revision + ' 版',
    text('确认后保留原答，相关诊断和已核验练习需要重新复核。', 'sub'),
  );
  for (const r of q.revisions) {
    revision.append(
      text(
        '第 ' +
          r.base_revision +
          ' 版 · ' +
          { pending: '待确认', accepted: '已确认', rejected: '已驳回', superseded: '已过期' }[r.status] +
          ' · ' +
          r.reason +
          '\n原文　' +
          r.before_text +
          '\n更正　' +
          r.after_text,
      ),
    );
    if (r.status === 'pending') {
      const decide = (approve) =>
        write('question_revision_review', { proposal_id: r.proposal_id, approve });
      revision.append(
        line(
          button('确认更正', () => decide(true), true),
          button('驳回更正', () => decide(false)),
        ),
      );
    }
  }
  revision.append(
    field('更正后的题干', question),
    field('修订理由', reason),
    button('预览修订', async () => {
      await write('question_revision_propose', {
        request_id: crypto.randomUUID(),
        question_id,
        base_revision: q.revision,
        question: question.value,
        reason: reason.value,
      });
      panel.lastElementChild.scrollIntoView();
    }),
  );
  openPanel('题目档案 · 题 ' + question_id, text(q.question), feedback, files, revision);
}
function readImage(file) {
  errorIf(file.size > 2000000, '图片不能超过 2 MB');
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(Error('无法读取图片'));
    reader.readAsDataURL(file);
  });
}

function sharing(row) {
  const stem = input(row.shared_stem || row.question, 'area');
  const set = async (scope) => {
    await act('share', { question_id: row.question_id, attempt_id: row.id, scope, stem: stem.value });
    await finish();
  };
  openPanel(
    '授权本机 Agent',
    text('默认私有。授权后，模型可能接收相关文字。图片须在题目档案单独授权。撤回不影响已取走的副本。'),
    field('仅授权下方文字时，请先删除姓名等个人信息', stem),
    button('只授权这段文字', () => set('stem'), true),
    text('完整授权包括题目、材料、来源、参考答案、本次原答与评分、失分原因及诊断历史。', 'sub'),
    button('授权本条完整文字', () => {
      if (confirm('确认本次作答的完整文字可供 Agent 读取？')) return set('full');
    }),
    button('撤回授权', () => set('private')),
  );
}
const grade8Course = '八年级上册 · 乘法公式（示例）';
bind('grade8', async () => {
  await refreshGraphs();
  const sample = graphs.find((g) => g.subject === '数学' && g.course === grade8Course);
  if (sample) {
    resetFilters();
    await refreshGraphs(sample.version);
    await view('graph');
    return;
  }
  graphImport();
});
function graphImport() {
  const subject = select(
    [...fields.subject.options].map((x) => [x.value, x.value]),
    '数学',
  );
  const course = input(grade8Course);
  const doc = input(
    JSON.stringify(
      {
        nodes: [
          { id: 'K', kind: 'chapter', name: '乘法公式与因式分解' },
          {
            id: 'A',
            kind: 'point',
            name: '完全平方公式',
            aliases: ['和的平方', '差的平方'],
            description: '(a±b)² = a² ± 2ab + b²。留意中间项的系数与符号。',
          },
          {
            id: 'B',
            kind: 'point',
            name: '多项式乘法',
            description: '把一个多项式的每一项与另一个多项式的每一项相乘，再合并同类项。',
          },
          { id: 'C', kind: 'point', name: '平方差公式', description: '(a+b)(a−b) = a²−b²。' },
          {
            id: 'D',
            kind: 'point',
            name: '公式法因式分解',
            description: '识别平方差或完全平方式，逆用乘法公式。',
          },
          {
            id: 'E',
            kind: 'point',
            name: '识别完全平方式',
            description: '检查首尾两项能否写成平方，中间项是否为两底数乘积的正负两倍。',
          },
        ],
        edges: [
          ['K', 'contains', 'A'],
          ['K', 'contains', 'B'],
          ['K', 'contains', 'C'],
          ['K', 'contains', 'D'],
          ['K', 'contains', 'E'],
          ['B', 'requires_before', 'A'],
          ['B', 'requires_before', 'C'],
          ['A', 'requires_before', 'E'],
          ['E', 'requires_before', 'D'],
          ['C', 'requires_before', 'D'],
          ['A', 'related', 'C'],
        ],
      },
      null,
      2,
    ),
    'area',
  );
  doc.rows = 10;
  doc.className = 'code';
  openPanel(
    '导入知识图谱',
    text(
      '下方是八年级数学示例，含 1 个章节、5 个知识点。可替换为 Agent 整理的完整图谱，请同步核对学科与课程名称。预检后确认发布才会生效。',
    ),
    line(field('学科', subject), field('课程名称', course)),
    field('知识点与关系', doc),
    button(
      '预检图谱',
      async () => {
        const { nodes, edges } = JSON.parse(doc.value);
        const p = await act('graph_preview', {
          subject: subject.value,
          course: course.value,
          nodes,
          edges,
        });
        if (p.preview_id === p.base) {
          modal.close();
          await refreshGraphs(p.base);
          await view('graph');
          return;
        }
        await preview(p.preview_id, p);
      },
      true,
    ),
  );
}
async function preview(id, p) {
  const g = await act('knowledge_search', { version: id, preview: true });
  const rows = g.nodes.map(
    (n) =>
      n.id +
      ' · ' +
      n.name +
      (n.aliases.length ? '（' + n.aliases.join('、') + '）' : '') +
      (n.description ? ' ' + n.description : ''),
  );
  const diff = (x) => '新增 ' + x.added + '，修改 ' + x.modified + '，移除 ' + x.removed;
  const msg = p ? '节点 ' + diff(p.nodes) + '\n关系 ' + diff(p.edges) : '请确认节点与关系后发布。';
  openPanel(
    '图谱预览 · V' + id,
    text(g.subject + ' / ' + g.course),
    text(msg, 'soft'),
    ...(g.removed_nodes?.length || g.removed_edges?.length
      ? [
          text('全量替换将移除以下节点和关系，请先核对。旧版本仍可查。', 'bad'),
          text([...g.removed_nodes, ...g.removed_edges.map((e) => e.join(' → '))].join('\n')),
        ]
      : []),
    text(rows.join('\n')),
    text(g.edges.map((e) => e.join(' → ')).join('\n'), 'sub'),
    line(
      button(
        '确认发布',
        async () => {
          await act('graph_publish', { preview_id: id });
          modal.close();
          await refreshGraphs(id);
          await view('graph');
        },
        true,
      ),
      button('生成 MCP 发布授权码', async () => {
        const r = await act('graph_approve', { preview_id: id });
        panel.append(text('仅用于本预览，10 分钟有效，使用一次后失效。\n' + r.approval, 'soft'));
      }),
    ),
  );
}
async function refreshGraphs(prefer = version()) {
  const { graphs: all } = await act('graph_list');
  drafts = all.filter((g) => !g.published);
  graphs = all.filter((g) => g.published);
  el('previews').hidden = !drafts.length;
  el('previews').textContent = '待发布 ' + drafts.length;
  el('course').replaceChildren(
    ...graphs.map((g) => new Option(g.subject + ' / ' + g.course + ' · V' + g.version, g.version)),
  );
  if (!graphs.length) el('course').add(new Option('还没有已发布图谱', ''));
  if (graphs.some((g) => g.version === prefer)) el('course').value = prefer;
  await selectCourse();
}
async function selectCourse() {
  const v = version();
  if (atlas?.version !== v) {
    graphSeq++;
    atlas = null;
    el('search').value = '';
    graphStatus('读取图谱中…');
  }
  const data = v ? await act('knowledge_search', { version: v }) : { nodes: [] };
  if (v !== version()) return;
  points = data.nodes;
  const prior = el('nodeFilter').value;
  el('nodeFilter').replaceChildren(
    new Option('不限知识点', ''),
    ...points.map((n) => new Option(n.name + ' · ' + n.id, n.id)),
  );
  if (points.some((n) => n.id === prior)) el('nodeFilter').value = prior;
  el('reportNode').replaceChildren(...options().map(([k, t]) => new Option(t, k)));
  el('transfer').hidden = !olderGraphs().length;
  el('results').replaceChildren();
}
function olderGraphs() {
  const g = graphs.find((x) => x.version === version());
  return g
    ? graphs.filter((x) => x.subject === g.subject && x.course === g.course && x.version < g.version)
    : [];
}
function switchPage(id) {
  el('flash').textContent = '';
  page = id;
  document.querySelector('h1').textContent = {
    notes: '我的错题本',
    graph: '知识图谱',
    daily: '今日复习',
  }[id];
  for (const b of document.querySelectorAll('[data-page]')) {
    const selected = b.dataset.page === id;
    b.classList.toggle('active', selected);
    el(b.dataset.page).hidden = !selected;
  }
}
async function view(id) {
  switchPage(id);
  if (id === 'graph') await renderGraph();
  if (id === 'daily') await daily();
  if (id === 'notes') await load();
}
async function showRecords(node, weak = false) {
  modal.close();
  resetFilters();
  el('nodeFilter').value = node;
  el('weak').value = weak ? '1' : '0';
  el('filters').open = true;
  await view('notes');
}
function topicCard(n) {
  const a = element('article', '', 'topic');
  a.append(
    line(
      element('h2', n.name),
      element('span', n.level || '章节', 'tag' + (n.level === '待巩固' ? ' bad' : '')),
    ),
    text([n.id, ...n.aliases, ...n.chapters.map((k) => names([k]))].join(' · '), 'sub'),
  );
  if (n.description) a.append(text(n.description));
  if (n.prerequisites.length) a.append(text('前置知识　' + names(n.prerequisites)));
  if (n.level) {
    a.append(
      text(
        '窗口 ' +
          n.n +
          ' 题 · 历史独立表现 ' +
          n.total +
          ' 次' +
          (n.last_at ? ' · ' + new Date(n.last_at).toLocaleDateString() : ''),
        'sub',
      ),
    );
    if (!n.n) a.append(text('暂无有效独立作答。', 'sub'));
    const why = element('details', '');
    why.append(
      element('summary', '判断依据 · ' + n.rule),
      text('同题只取最近一次。两道连续正确为初步掌握，三道跨日正确为较熟练。'),
    );
    for (const ev of n.evidence) {
      why.append(
        button(
          '作答 ' +
            ev.attempt_id +
            ' · ' +
            (ev.signal === 'positive' ? '正向' : '失分') +
            ' · V' +
            ev.source_version,
          async () => {
            const data = await act('attempt_get', { attempt_id: ev.attempt_id });
            await diagnose(data.row);
          },
        ),
      );
    }
    a.append(why);
  }
  const controls = line(
    button('查考点', () => showRecords(n.id)),
    button('查失分', () => showRecords(n.id, true)),
  );
  if (n.level) controls.append(button('开始练习', () => recommend(n.id), true));
  a.append(controls);
  return a;
}
// One published dashboard supplies both views. Keep viewport state only for that version.
let atlas,
  cardsMode = false;
const viewport = el('viewport'),
  plane = el('plane');
const pinWidth = 164,
  pinHeight = 66,
  dx = 244,
  dy = 108;

function graphStatus(message, retry = false) {
  el('graphStatus').replaceChildren(document.createTextNode(message));
  if (retry)
    el('graphStatus').append(
      button('重试', async () => {
        await refreshGraphs();
        await view('graph');
      }),
    );
  el('atlas').hidden = el('matches').hidden = true;
  el('pins').replaceChildren();
  el('wires').replaceChildren();
  el('topics').replaceChildren();
  el('inspector').replaceChildren();
}
async function renderGraph() {
  const id = ++graphSeq,
    v = version();
  if (!v) return graphStatus('先导入知识图谱，或让 Agent 提交预览。');
  try {
    const data = await act('dashboard', { version: v });
    if (id !== graphSeq || version() !== v || page !== 'graph') return;
    atlas = new KnowledgeMap(data, atlas?.version === v ? atlas : null);
  } catch (err) {
    if (id === graphSeq && version() === v) graphStatus('图谱读取失败，请重试。', true);
    return;
  }
  el('graphStatus').replaceChildren();
  showGraphMode(cardsMode);
}

function showGraphMode(cards) {
  cardsMode = cards;
  el('mapMode').setAttribute('aria-pressed', !cards);
  el('cardsMode').setAttribute('aria-pressed', cards);
  if (!atlas || atlas.version !== version() || el('graphStatus').textContent) return;
  el('topics').replaceChildren();
  el('atlas').hidden = cards;
  if (!cards) atlas.draw();
  else el('inspector').replaceChildren();
  searchGraph();
}

function searchGraph() {
  const matches = el('matches');
  matches.replaceChildren();
  matches.hidden = true;
  if (!atlas || atlas.version !== version() || el('graphStatus').textContent) return;
  const q = el('search').value.trim().toLowerCase();
  const results = [...atlas.nodes.values()].filter(
    (n) => !q || [n.id, n.name, ...n.aliases].some((s) => s.toLowerCase().includes(q)),
  );
  if (cardsMode) {
    el('topics').replaceChildren(...results.map(topicCard));
    if (!results.length) el('topics').append(text('未找到匹配知识点。'));
  } else if (q) {
    matches.hidden = false;
    matches.append(element('small', results.length + ' 项'));
    results.sort((a, b) => Number(b.id.toLowerCase() === q) - Number(a.id.toLowerCase() === q));
    for (const n of results)
      matches.append(
        button(n.name + ' · ' + n.id, () => {
          el('search').value = '';
          searchGraph();
          atlas.select(n.id, true);
        }),
      );
  }
}

// A point remains visible as long as any expanded chapter still leads to it.
class KnowledgeMap {
  constructor(data, prior) {
    this.version = data.version;
    this.nodes = new Map(data.nodes.map((n) => [n.id, n]));
    this.edges = data.edges;
    this.children = new Map();
    const contained = new Set();
    for (const [a, kind, b] of this.edges) {
      if (kind !== 'contains') continue;
      if (!this.children.has(a)) this.children.set(a, []);
      this.children.get(a).push(b);
      contained.add(b);
    }
    this.roots = [...this.nodes.keys()]
      .filter((k) => !contained.has(k))
      .sort((a, b) => Number(this.children.has(b)) - Number(this.children.has(a)));
    this.folded = prior?.folded ?? new Set(data.nodes.length > 40 ? this.children.keys() : []);
    this.selected = prior?.selected;
    this.camera = prior?.camera;
    this.trace = prior?.trace;
    this.deep = prior?.deep;
  }

  layout() {
    const ids = new Set(this.roots);
    for (const k of ids) {
      if (!this.folded.has(k)) for (const child of this.children.get(k) || []) ids.add(child);
    }
    this.lines = this.edges.filter(
      ([a, kind, b]) => ids.has(a) && ids.has(b) && !(kind === 'contains' && this.folded.has(a)),
    );
    // Longest path ranks for the two directed acyclic relations. Related is undirected.
    const pos = new Map([...ids].map((k) => [k, { rank: 0, incoming: 0, next: [] }]));
    for (const [a, kind, b] of this.lines) {
      if (kind === 'related') continue;
      pos.get(a).next.push(pos.get(b));
      pos.get(b).incoming++;
    }
    const ready = [...pos.values()].filter((p) => !p.incoming);
    for (const p of ready)
      for (const child of p.next) {
        child.rank = Math.max(p.rank + 1, child.rank);
        if (!--child.incoming) ready.push(child);
      }
    const ranks = [];
    for (const p of pos.values()) (ranks[p.rank] ??= []).push(p);
    // Pack wide ranks in multiple columns so large chapter overviews stay usable.
    let columns = 0,
      rows = 0;
    for (const rank of ranks) {
      const cols = Math.max(1, Math.ceil(Math.sqrt(rank.length / 9)));
      const height = Math.ceil(rank.length / cols);
      rank.forEach((p, i) => {
        p.x = (columns + Math.floor(i / height)) * dx;
        p.y = ((i % height) - (height - 1) / 2) * dy;
      });
      rows = Math.max(rows, height);
      columns += cols;
    }
    this.width = (columns - 1) * dx + pinWidth;
    this.height = (rows - 1) * dy + pinHeight;
    for (const p of pos.values()) p.y += ((rows - 1) * dy) / 2;
    this.pos = pos;
  }

  wire([a, kind, b]) {
    const from = this.pos.get(a),
      to = this.pos.get(b);
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    path.dataset.edge = kind;
    const x = from.x + pinWidth,
      y = from.y + pinHeight / 2,
      u = to.x,
      v = to.y + pinHeight / 2;
    let d;
    if (from.x === to.x) {
      d = 'M' + x + ' ' + y + ' C' + (x + 44) + ' ' + y + ' ' + (x + 44) + ' ' + v + ' ' + x + ' ' + v;
    } else if (Math.abs(to.x - from.x) === dx) {
      const start = from.x < to.x ? x : from.x;
      const end = from.x < to.x ? u : u + pinWidth;
      const mid = (start + end) / 2;
      const offset = kind === 'related' ? 15 : 0;
      d = `M${start} ${y + offset} C${mid} ${y + offset} ${mid} ${v + offset} ${end} ${v + offset}`;
    } else {
      // Long links use the outer margins, turning only in the gutters between columns.
      const sign = from.x < to.x ? 1 : -1;
      const start = sign > 0 ? x : from.x;
      const end = sign > 0 ? u : u + pinWidth;
      const lane = kind === 'related' ? 3 : (Math.round(from.y / dy) + Math.round(to.x / dx)) % 3;
      const gap = sign * (15 + lane * 12);
      const top = y + v < this.height;
      const level = top ? -12 - 5 * lane : this.height + 12 + 5 * lane;
      const offset = (top ? -1 : 1) * (10 + lane * 4);
      d = `M${start} ${y + offset} H${start + gap} V${level} H${end - gap} V${v + offset} H${end}`;
    }
    path.setAttribute('d', d);
    if (kind === 'requires_before') {
      path.setAttribute('marker-end', 'url(#requiresArrow)');
      if (this.trace?.has(a) && this.trace.has(b) && (this.deep || b === this.selected))
        path.classList.add('traced');
    }
    return path;
  }

  draw(reset = false) {
    this.layout();
    if (!this.pos.has(this.selected)) this.selected = this.trace = null;
    el('mapCount').textContent =
      this.pos.size + ' / ' + this.nodes.size + ' 节点 · ' + this.lines.length + ' 条关系';
    plane.classList.toggle('tracing', !!this.trace);
    const wires = document.createDocumentFragment();
    for (const edge of this.lines) wires.append(this.wire(edge));
    el('wires').replaceChildren(wires);
    const pins = document.createDocumentFragment();
    for (const [k, p] of this.pos) {
      const n = this.nodes.get(k);
      const pin = element('button', '');
      pin.onclick = () => this.select(k);
      p.pin = pin;
      pin.dataset.node = k;
      if (n.level) pin.dataset.level = n.level;
      pin.setAttribute('aria-pressed', k === this.selected);
      if (this.trace?.has(k)) pin.classList.add('traced');
      const state = n.level || (this.folded.has(k) ? '▸ 章节' : '▾ 章节');
      pin.append(element('span', n.name), element('span', state + ' · ' + k));
      pin.title = n.name + ' · ' + k;
      Object.assign(pin.style, {
        left: p.x + 'px',
        top: p.y + 'px',
        width: pinWidth + 'px',
        height: pinHeight + 'px',
      });
      pin.onfocus = () => {
        if (pin.matches(':focus-visible')) this.reveal(k);
      };
      pins.append(pin);
    }
    el('pins').replaceChildren(pins);
    if (!this.camera || reset) this.fit();
    else {
      this.transform();
      if (this.selected) this.reveal(this.selected);
    }
    this.details();
  }

  fit() {
    const z = Math.min(
      1.15,
      viewport.clientWidth / (this.width + 90),
      viewport.clientHeight / (this.height + 64),
    );
    this.camera = {
      z,
      x: (viewport.clientWidth - this.width * z) / 2,
      y: (viewport.clientHeight - this.height * z) / 2,
    };
    this.transform();
  }
  transform() {
    const { x, y, z } = this.camera;
    plane.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + z + ')';
    el('scale').textContent = Math.round(z * 1000) / 10 + '%';
  }
  zoom(factor, x = viewport.clientWidth / 2, y = viewport.clientHeight / 2) {
    const c = this.camera;
    const z = Math.min(
      2.5,
      Math.max(
        Math.min(
          0.1,
          viewport.clientWidth / (this.width + 90),
          viewport.clientHeight / (this.height + 64),
        ),
        c.z * factor,
      ),
    );
    this.camera = { z, x: x + ((c.x - x) * z) / c.z, y: y + ((c.y - y) * z) / c.z };
    this.transform();
  }
  reveal(k, center = false) {
    const p = this.pos.get(k),
      c = this.camera;
    const w = viewport.clientWidth,
      h = viewport.clientHeight;
    if (
      !center &&
      c.x + p.x * c.z >= 0 &&
      c.x + (p.x + pinWidth) * c.z <= w &&
      c.y + p.y * c.z >= 0 &&
      c.y + (p.y + pinHeight) * c.z <= h
    )
      return;
    if (center) c.z = Math.min((w - 20) / pinWidth, Math.max(1, c.z));
    c.x = w / 2 - (p.x + pinWidth / 2) * c.z;
    c.y = h / 2 - (p.y + pinHeight / 2) * c.z;
    this.transform();
  }
  select(k, locate = false) {
    const redraw = this.trace || !this.pos.has(k);
    this.pos.get(this.selected)?.pin.setAttribute('aria-pressed', false);
    this.selected = k;
    this.trace = null;
    if (redraw) {
      if (!this.pos.has(k)) for (const parent of this.nodes.get(k).chapters) this.folded.delete(parent);
      this.draw();
    } else {
      this.pos.get(k).pin.setAttribute('aria-pressed', true);
      this.details();
    }
    this.reveal(k, locate || (this.camera.z < 0.65 && !this.children.has(k)));
    const detail = el('inspector');
    detail.focus({ preventScroll: true });
    if (matchMedia('(max-width:900px)').matches) detail.scrollIntoView({ block: 'nearest' });
  }
  fold(keys, collapse) {
    this.trace = null;
    for (const k of keys) {
      if (collapse) this.folded.add(k);
      else this.folded.delete(k);
    }
    this.draw(true);
  }
  follow(deep) {
    this.deep = deep;
    this.trace = new Set([this.selected]);
    for (const k of this.trace) {
      if (!this.pos.has(k)) for (const parent of this.nodes.get(k).chapters) this.folded.delete(parent);
      if (deep || k === this.selected)
        for (const next of this.nodes.get(k).prerequisites) this.trace.add(next);
    }
    this.draw(true);
    el('inspector').focus({ preventScroll: true });
  }
  details() {
    const box = el('inspector'),
      n = this.nodes.get(this.selected);
    box.replaceChildren();
    if (!n) {
      const intro = element('article');
      intro.append(element('h2', '图谱概览'), text('选择节点，查看作答依据、错题与练习。', 'sub'));
      const levels = new Map();
      for (const item of this.nodes.values()) {
        const level = item.level || '章节';
        levels.set(level, (levels.get(level) || 0) + 1);
      }
      for (const level of ['待巩固', '验证中', '初步掌握', '较熟练', '未知', '章节']) {
        if (!levels.has(level)) continue;
        const label = element('span', level, 'tag');
        label.dataset.level = level;
        intro.append(line(label, text(levels.get(level) + ' 个')));
      }
      intro.append(
        text('拖动画布平移，使用方向键或加减键调整视野。前置箭头从先学的知识指向后续知识。', 'sub'),
      );
      box.append(intro);
      return;
    }
    const article = topicCard(n);
    const close = button('收起详情', () => {
      this.trace = this.selected = null;
      this.draw();
      viewport.focus();
    });
    close.className = 'closeDetail';
    article.prepend(close);
    box.append(article);
    if (this.children.has(n.id)) {
      const expand = this.folded.has(n.id);
      article.append(button(expand ? '展开章节' : '收起章节', () => this.fold([n.id], !expand)));
    }
    if (!n.level) return;
    const related = [];
    for (const [a, kind, b] of this.edges)
      if (kind === 'related' && (a === n.id || b === n.id)) related.push(a === n.id ? b : a);
    if (related.length) article.append(text('关联知识　' + names(related), 'sub'));
    const group = element('div', '', 'group');
    group.append(
      line(
        button('直接前置', () => this.follow(false)),
        button('全部前置', () => this.follow(true)),
      ),
    );
    article.append(group);
    if (!this.trace) return;
    const list = element('div');
    list.id = 'traceList';
    const prior = [...this.trace].slice(1).map((k) => this.nodes.get(k));
    list.append(text((this.deep ? '全部' : '直接') + '前置 · ' + prior.length + ' 个'));
    if (!prior.length) list.append(text('没有前置知识点。', 'sub'));
    else if (!prior.some((p) => p.level === '待巩固'))
      list.append(text('当前没有待巩固的前置点。', 'sub'));
    for (const level of ['待巩固', '未知', '验证中', '初步掌握', '较熟练']) {
      const items = prior.filter((p) => p.level === level);
      if (!items.length) continue;
      list.append(element('small', level + ' · ' + items.length));
      for (const p of items) list.append(button(p.name + ' · ' + p.id, () => this.select(p.id, true)));
    }
    group.append(
      button('退出追溯', () => {
        this.trace = null;
        this.draw();
        this.reveal(n.id);
      }),
      list,
    );
  }
}
bind('mapMode', () => showGraphMode(false));
bind('cardsMode', () => showGraphMode(true));
bind('fit', () => atlas.fit());
bind('zoomIn', () => atlas.zoom(1.25));
bind('zoomOut', () => atlas.zoom(0.8));
bind('foldAll', () => atlas.fold(atlas.children.keys(), true));
bind('expandAll', () => atlas.fold(atlas.children.keys(), false));
el('search').oninput = searchGraph;
el('search').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.isComposing) el('matches').querySelector('button')?.click();
};
viewport.onkeydown = (e) => {
  const offsets = { ArrowRight: [-50, 0], ArrowLeft: [50, 0], ArrowUp: [0, 50], ArrowDown: [0, -50] };
  if (e.key === '+' || e.key === '=') atlas.zoom(1.25);
  else if (e.key === '-') atlas.zoom(0.8);
  else if (Object.hasOwn(offsets, e.key)) {
    const [x, y] = offsets[e.key];
    atlas.camera.x += x;
    atlas.camera.y += y;
    atlas.transform();
  } else return;
  e.preventDefault();
};
viewport.addEventListener(
  'wheel',
  (e) => {
    if (e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const r = viewport.getBoundingClientRect();
    atlas.zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
  },
  { passive: false },
);
let drag;
viewport.onpointerdown = (e) => {
  if (!e.isPrimary || e.button !== 0) return;
  e.target.setPointerCapture(e.pointerId);
  drag = { id: e.pointerId, x: e.clientX, y: e.clientY, original: { ...atlas.camera }, atlas };
};
viewport.onpointermove = (e) => {
  if (!drag || drag.id !== e.pointerId || drag.atlas !== atlas) return;
  const x = e.clientX - drag.x,
    y = e.clientY - drag.y;
  if (Math.hypot(x, y) < 5 && !viewport.hasPointerCapture(e.pointerId)) return;
  viewport.setPointerCapture(e.pointerId);
  atlas.camera.x = drag.original.x + x;
  atlas.camera.y = drag.original.y + y;
  atlas.transform();
};
viewport.onpointerup = viewport.onpointercancel = () => {
  drag = null;
};
window.addEventListener('resize', () => {
  if (page === 'graph' && !el('atlas').hidden) atlas.fit();
});
function migrate() {
  const old = select(olderGraphs().map((x) => [x.version, 'V' + x.version]));
  const mapping = input('{"A":["B","C"]}', 'area');
  const v = version();
  openPanel(
    '迁入 V' + v + ' 的证据',
    field('旧版本', old),
    field('旧编号 → 新编号列表，删除时填写空列表', mapping),
    button(
      '预览受影响记录',
      async () => {
        const args = { source: Number(old.value), version: v, mapping: JSON.parse(mapping.value) };
        const r = await act('migration_preview', args);
        const rows = Object.entries(r.changes).map(([id, x]) =>
          text(id + ' · ' + x.kind + ' · ' + x.questions + ' 题 · ' + x.evidence + ' 条证据'),
        );
        const choices = Object.create(null);
        for (const item of r.items) {
          const s = select([
            ['', '不迁移'],
            ...r.changes[item.node].targets.map((k) => [k, names([k])]),
          ]);
          s.value = item.destination || '';
          rows.push(field('作答 ' + item.attempt_id + ' · ' + item.node + ' · ' + item.signal, s));
          (choices[item.attempt_id] ??= {})[item.node] = s;
        }
        const save = async (clear) => {
          const selected = Object.create(null);
          for (const [aid, items] of Object.entries(choices))
            for (const [k, s] of Object.entries(items)) {
              if (s.value && !clear) (selected[aid] ??= {})[k] = s.value;
            }
          await act('migration_apply', { ...args, choices: selected, expected: r.items });
          await finish();
        };
        openPanel(
          '逐条核对迁移目标',
          ...rows,
          text('仅影响列出的旧点。原版本不变，选「不迁移」将撤销该条已有映射。', 'sub'),
          line(
            button('确认迁移', () => save(false), true),
            button('撤销本批映射', () => {
              if (confirm('确认撤销以上映射？')) return save(true);
            }),
          ),
        );
      },
      true,
    ),
  );
}
const signalNames = { positive: '正确使用', negative: '失分', uncertain: '证据不足' };
const statusNames = {
  pending: '待复核',
  accepted: '已确认',
  superseded: '已替换',
  rejected: '已驳回',
  withdrawn: '已撤销',
};
async function diagnose(row, source = null) {
  const a = row.id;
  const { history } = await act('diagnosis_history', { attempt_id: a });
  // A delayed grading response must not reopen a dismissed or replaced panel.
  if (source && (!modal.open || !panel.contains(source))) return;
  const latest = history[0];
  const decide = async (decision) => {
    await act('diagnosis_review', { attempt_id: a, revision: latest.revision, decision });
    await finish();
  };
  const header = [
    text(row.question),
    element('aside', '原答　' + row.answer),
    text([row.outcome, row.help, row.reason].filter(Boolean).join(' · '), 'sub'),
  ];
  if (row.material) header.push(text(row.material, 'sub'));
  if (row.has_image) {
    const image = element('img', '');
    image.src = '/image/' + row.question_id;
    image.alt = '原题图片';
    header.push(image);
  }
  if (row.solution) header.push(text('参考　' + row.solution));
  const valid = graphs.filter((x) => x.subject === row.subject);
  if (!valid.length) header.push(text('请先导入' + row.subject + '图谱。', 'soft'));
  else header.push(button(latest ? '修改或改挂' : '添加诊断', () => composer(row, latest, valid)));
  if (latest?.status === 'pending')
    header.push(
      line(
        button('确认诊断', () => decide('accept'), true),
        button('驳回', () => decide('reject')),
      ),
    );
  else if (history.some((x) => x.status === 'accepted'))
    header.push(button('撤销有效诊断', () => decide('withdraw')));
  for (const d of history) {
    const detail = d.detail;
    const section = element('div', '', 'soft');
    section.append(
      element('h3', statusNames[d.status] + ' · 修订 ' + d.revision + ' · V' + d.version),
      text('考点　' + detail.tested.map((k) => d.titles[k] + ' (' + k + ')').join('、')),
      text(detail.cause || '未归因'),
    );
    for (const e of detail.evidence)
      section.append(
        text(
          d.titles[e.node] +
            ' · ' +
            signalNames[e.signal] +
            ' · 把握' +
            { low: '低', medium: '中', high: '高' }[e.confidence] +
            '\n「' +
            e.locator +
            '」',
        ),
      );
    if (detail.pending.length) section.append(text('待匹配　' + detail.pending.join('、')));
    if (detail.follow_up) section.append(text('追问　' + detail.follow_up));
    section.append(
      text((d.reviewer || '提案') + ' · ' + new Date(d.reviewed || d.created).toLocaleString(), 'sub'),
    );
    header.push(section);
  }
  openPanel('诊断与复核 · 作答 ' + a, ...header);
}
async function composer(row, latest, valid) {
  const initial =
    valid.find((g) => g.version === latest?.version) ||
    valid.find((g) => g.version === version()) ||
    valid[0];
  const course = select(
    valid.map((g) => [g.version, g.course + ' V' + g.version]),
    initial.version,
  );
  const d = latest?.detail;
  const cause = input(d?.cause || row.reason || ''),
    pending = input(d?.pending.join('、') || ''),
    follow = input(d?.follow_up || '');
  const container = element('div', '');
  let choices = [],
    lines = [];
  function add(k, ev) {
    const s = select(choices, k),
      signal = select([['', '仅考查'], ...Object.entries(signalNames)], ev?.signal);
    const where = input(ev?.locator || ''),
      confidence = select(
        [
          ['medium', '中'],
          ['high', '高'],
          ['low', '低'],
        ],
        ev?.confidence,
      );
    const part = element('div', '', 'soft');
    const item = { s, signal, where, confidence };
    lines.push(item);
    part.append(
      line(field('知识点', s), field('表现', signal), field('把握', confidence)),
      field('引用原答片段（仅考查可空）', where),
      button('移除', () => {
        lines = lines.filter((x) => x !== item);
        part.remove();
      }),
    );
    container.append(part);
  }
  async function populate() {
    const g = await act('knowledge_search', { version: Number(course.value) });
    choices = g.nodes.filter((n) => n.kind === 'point').map((n) => [n.id, n.name + ' · ' + n.id]);
    container.replaceChildren();
    lines = [];
    if (d && Number(course.value) === latest.version)
      for (const k of d.tested)
        add(
          k,
          d.evidence.find((e) => e.node === k),
        );
  }
  await populate();
  course.onchange = () => populate().catch(showError);
  openPanel(
    '拟定诊断',
    element('aside', row.answer),
    field('课程', course),
    field('失分原因（可单独记录）', cause),
    container,
    button('添加考点', () => add()),
    field('待匹配词（顿号分隔）', pending),
    field('需要追问的问题', follow),
    button(
      '提交复核',
      async () => {
        const evidence = lines
          .filter((x) => x.signal.value)
          .map((x) => ({
            node: x.s.value,
            signal: x.signal.value,
            locator: x.where.value || (x.signal.value === 'uncertain' ? '缺少过程' : ''),
            confidence: x.confidence.value,
          }));
        await act('diagnosis_propose', {
          attempt_id: row.id,
          version: Number(course.value),
          tested: lines.map((x) => x.s.value),
          cause: cause.value,
          pending: pending.value
            .split('、')
            .map((s) => s.trim())
            .filter(Boolean),
          follow_up: follow.value,
          evidence,
          expected_revision: latest?.revision || 0,
        });
        await load();
        await diagnose(row);
      },
      true,
    ),
  );
}
const kinds = { similar: '相似题', advanced: '拔高题', diagnostic: '诊断题' };
async function links(row) {
  const items = (await act('practice_links', { question_id: row.question_id })).links;
  const views = [text(row.question), button('挂载练习题', () => attach(row))];
  if (!items.length) views.push(text('暂无关联练习。可先录入带参考答案的题目，再按编号挂载。', 'sub'));
  for (const l of items) {
    const outgoing = l.origin === row.question_id;
    const box = element('div', '', 'soft');
    box.append(
      element('h3', kinds[l.kind] + ' · ' + (outgoing ? '练习题 ' + l.target : '来自原题 ' + l.origin)),
      text(
        'V' +
          l.version +
          ' · ' +
          l.node +
          ' · ' +
          l.reason +
          (l.extra ? ' · ' + l.extra : '') +
          ' · ' +
          (l.source || '未注明来源'),
      ),
    );
    if (!outgoing) box.append(button('查看原题', async () => links(await readQuestion(l.origin))));
    if (l.status === 'verified')
      box.append(
        button('练习此题', async () => play(await act('practice_open', { link_id: l.link_id }))),
      );
    else if (l.status === 'draft')
      box.append(
        button('核验草稿', async () => {
          const q = await readQuestion(l.target);
          const decide = async (approve) => {
            await act('practice_review', { link_id: l.link_id, approve });
            await links(row);
          };
          openPanel(
            '核验练习题',
            text(q.material),
            text(q.question),
            text('参考答案或评分要点　' + (q.solution || '缺失'), 'soft'),
            text('核验通过后，练习题面可由 Agent 获取，参考答案不会出现在推荐中。'),
            line(
              button('核验通过', () => decide(true), true),
              button('拒绝', () => decide(false)),
            ),
          );
        }),
      );
    else box.append(text('已拒绝'));
    views.push(box);
  }
  openPanel('关联练习 · 题 ' + row.question_id, ...views);
}
function attach(row) {
  needGraph();
  errorIf(graphs.find((g) => g.version === version()).subject !== row.subject, '请先选择同学科课程。');
  const node = select(options()),
    kind = select(Object.entries(kinds)),
    target = input('', 'number');
  const reason = input(),
    extra = input(),
    requires = select(options());
  requires.multiple = true;
  requires.selectedIndex = -1;
  const question = input('', 'area'),
    solution = input('', 'area');
  const key = crypto.randomUUID();
  openPanel(
    '挂载到题 ' + row.question_id,
    line(field('训练目标', node), field('练习类型', kind)),
    field('已有题号（留空则在下方新建）', target),
    field('新题题干', question),
    field('参考答案或量规', solution),
    field('共同技能或关联理由', reason),
    field('拔高题的新增要求', extra),
    field('需要先掌握的点（可多选）', requires),
    button(
      '保存草稿',
      async () => {
        errorIf(
          !reason.value.trim() || (kind.value === 'advanced' && !extra.value.trim()),
          '请补充关联理由或拔高新增要求。',
        );
        if (!target.value) {
          errorIf(!solution.value.trim(), '新练习需要参考答案。');
          const q = await post('records', {
            request_id: key,
            subject: row.subject,
            question: question.value,
            solution: solution.value,
            source: '手动创建',
          });
          target.value = q.question_id;
        }
        await act('practice_attach', {
          version: version(),
          node: node.value,
          origin: row.question_id,
          target: Number(target.value),
          kind: kind.value,
          reason: reason.value,
          extra: extra.value,
          requires: [...requires.selectedOptions].map((o) => o.value),
        });
        await load();
        await links(row);
      },
      true,
    ),
  );
}
async function recommend(node, exclude = []) {
  const r = await act('practice_next', { version: version(), node, exclude });
  if (!r.question) return openPanel('待补题', text(r.reason));
  r.reason = '练习目标　' + names([node]) + ' · ' + r.reason;
  play(r, () => recommend(node, [...exclude, r.question.question_id]));
}
function play(r, skip) {
  const q = r.question;
  const answer = input('', 'area'),
    help = select(['独立', '提示', '猜测', '看过答案'].map((k) => [k, k]));
  const key = crypto.randomUUID();
  const controls = line(
    button(
      '提交原答',
      async () => {
        const result = await post('records', {
          request_id: key,
          question_id: q.question_id,
          answer: answer.value,
          help: help.value,
        });
        const row = (await act('attempt_get', { attempt_id: result.id })).row;
        const grading = line();
        const grade = async (outcome) => {
          await act('grade', { attempt_id: row.id, outcome });
          await load();
          await diagnose({ ...row, outcome }, grading);
        };
        await load();
        if (!modal.open || !panel.contains(controls)) return;
        grading.append(...['正确', '部分正确', '错误'].map((s) => button(s, () => grade(s))));
        openPanel(
          '对照答案',
          text(q.question),
          element('aside', '我的原答　' + row.answer),
          text('参考　' + (row.solution || '暂无参考答案'), 'soft'),
          text('核对后标记结果，再确认各知识点的证据。'),
          grading,
        );
      },
      true,
    ),
  );
  if (skip) controls.append(button('换一题', skip));
  openPanel(
    kinds[r.kind] || '独立练习',
    text(
      (r.reason || '') + (r.attempt_ids?.length ? ' · 依据作答 ' + r.attempt_ids.join('、') : ''),
      'sub',
    ),
    text(q.material),
    element('h3', q.question),
    field('独立写下解题过程', answer),
    field('作答方式', help),
    controls,
  );
}
async function daily() {
  const tasks = el('tasks');
  tasks.replaceChildren();
  if (!version()) return tasks.append(text('请先发布图谱。'));
  const limit = Number(el('limit').value),
    interval = Number(el('interval').value);
  const plan = await act('review_plan', { version: version(), limit, interval });
  localStorage.setItem('lrPlan', JSON.stringify([limit, interval]));
  tasks.append(
    text(
      '今日已练 ' +
        plan.completed +
        ' 题 · 到期 ' +
        plan.due.length +
        ' 个知识点 · 本次安排 ' +
        plan.tasks.length +
        ' 题',
      'sub',
    ),
  );
  if (!plan.due.length)
    tasks.append(text('暂无到期任务。确认有效的独立作答后，这里会按间隔安排复习。', 'soft'));
  for (const item of plan.due) {
    const task = plan.tasks.find((t) => t.node === item.node);
    const box = element('article', '');
    box.append(
      element('h2', item.name),
      text('上次 ' + item.last + ' · 间隔 ' + item.interval + ' 天 · 到期 ' + item.due),
    );
    if (task) box.append(button('开始复习', () => play(task), true));
    else box.append(text(plan.missing.includes(item.name) ? '待补新题' : '已达今日题量', 'sub'));
    const until = input('', 'date');
    box.append(
      line(
        field('推迟至', until),
        button('推迟', async () => {
          await act('review_delay', { version: version(), node: item.node, until: until.value });
          await daily();
        }),
      ),
    );
    tasks.append(box);
  }
}
async function report() {
  needGraph();
  const baseline = el('baseline').value;
  errorIf(!baseline, '请选择首次学习日。');
  const r = await act('review_report', {
    version: version(),
    node: el('reportNode').value,
    baseline,
    interval: Number(el('interval').value),
  });
  el('results').replaceChildren(
    text(
      '原题重做 ' +
        r.repeat_correct +
        '/' +
        r.repeat_total +
        ' · 延时新题首次独立正确 ' +
        (r.new_total
          ? r.new_correct + '/' + r.new_total + '（' + Math.round(100 * r.rate) + '%）'
          : '暂无数据（有效样本 0）') +
        '\n提示或非独立 ' +
        r.assisted +
        ' · 待判定 ' +
        r.unknown +
        ' · 实际间隔（天） ' +
        (r.days.join('、') || '—'),
      'soft',
    ),
  );
}
function bind(id, fn) {
  el(id).onclick = () => Promise.resolve().then(fn).catch(showError);
}
bind('close', () => modal.close());
bind('import', graphImport);
bind('previews', () =>
  openPanel(
    '待发布图谱',
    ...drafts.map((d) =>
      button(d.subject + ' · ' + d.course + ' V' + d.version, () => preview(d.version)),
    ),
  ),
);
bind('transfer', migrate);
bind('refreshPlan', daily);
bind('report', report);
bind('clearFilters', () => {
  resetFilters();
  return load();
});
for (const b of document.querySelectorAll('[data-page]'))
  b.onclick = async () => {
    try {
      await refreshGraphs();
      await view(b.dataset.page);
    } catch (e) {
      if (b.dataset.page === 'graph') {
        switchPage('graph');
        graphStatus('图谱读取失败，请重试。', true);
      } else showError(e);
    }
  };
bind('sync', async () => {
  try {
    await refreshGraphs();
    await view(page);
  } catch (e) {
    if (page === 'graph') graphStatus('图谱读取失败，请重试。', true);
    else throw e;
  }
});
for (const k of ['nodeFilter', 'weak', 'since', 'until'])
  el(k).onchange = () => {
    offset = 0;
    load().catch(showError);
  };
el('course').onchange = () => {
  resetFilters();
  selectCourse()
    .then(() => view(page))
    .catch((e) => (page === 'graph' ? graphStatus('图谱读取失败，请重试。', true) : showError(e)));
};

const preferences = JSON.parse(localStorage.getItem('lrPlan') || '[1,3]');
el('limit').value = preferences[0];
el('interval').value = preferences[1];
load()
  .then(() => refreshGraphs())
  .catch(showError);
