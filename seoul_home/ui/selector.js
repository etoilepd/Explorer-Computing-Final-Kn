const NS = 'http://www.w3.org/2000/svg';
const INITIALS = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ';
const clean = (text) => text.normalize('NFKC').replace(/\s/g, '');
const phonemes = (text) => clean(text).normalize('NFD');
const initials = (text) => [...text].map(c => {
  const i = c.charCodeAt(0) - 0xac00;
  return i >= 0 && i < 11172 ? INITIALS[Math.floor(i / 588)] : c;
}).join('');

function matches(label, query) {
  if (clean(label).includes(clean(query))) return true;
  if (/^[ㄱ-ㅎ\s]+$/.test(query)) return initials(label).replace(/\s/g, '').includes(query.replace(/\s/g, ''));
  const value = phonemes(query);
  // 조합을 마치지 않은 마지막 글자도 검색하도록 초·중·종성을 비교합니다.
  return phonemes(label).includes(value);
}

function element(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text) node.textContent = text;
  return node;
}

export default function ({parentElement, data, setTriggerValue}) {
  const root = parentElement.querySelector('.selector');
  if (!root || !data?.shapes?.length) return;
  const oldQuery = root.querySelector('input')?.value ?? '';
  const wasOpen = root.querySelector('.popover')?.hidden === false;
  const shell = element('div', 'map-shell' + (data.small ? ' small' : ''));
  const map = document.createElementNS(NS, 'svg');
  let view = {x:0,y:0,w:720,h:440};
  try { if (root.dataset.mapView) view = JSON.parse(root.dataset.mapView); } catch (_) {}
  function applyView() {
    map.setAttribute('viewBox', `${view.x} ${view.y} ${view.w} ${view.h}`);
    root.dataset.mapView = JSON.stringify(view);
  }
  applyView();
  function zoom(factor, rx=.5, ry=.5) {
    const width = Math.min(720,Math.max(90,view.w * factor));
    const height = width * 440 / 720;
    view = {x:view.x + (view.w-width)*rx,y:view.y + (view.h-height)*ry,w:width,h:height};
    if (width === 720) view = {x:0,y:0,w:720,h:440};
    applyView();
  }
  map.addEventListener('wheel', event => {
    event.preventDefault();
    const cursor=map.createSVGPoint(); cursor.x=event.clientX; cursor.y=event.clientY;
    const point=cursor.matrixTransform(map.getScreenCTM().inverse());
    zoom(event.deltaY < 0 ? .8 : 1.25,
         (point.x-view.x)/view.w,(point.y-view.y)/view.h);
  }, {passive:false});
  let drag = null;
  let dragged = false;
  map.addEventListener('pointerdown',event => {
    if (event.button !== 0) return;
    dragged=false;
    drag={id:event.pointerId,x:event.clientX,y:event.clientY,view:{...view},scale:map.getScreenCTM().a};
  });
  map.addEventListener('pointermove',event => {
    if (!drag || event.pointerId !== drag.id) return;
    const dx=event.clientX-drag.x, dy=event.clientY-drag.y;
    if (!dragged && Math.hypot(dx,dy)<5) return;
    dragged=true;
    map.setPointerCapture(event.pointerId);
    view={...drag.view,x:drag.view.x-dx/drag.scale,y:drag.view.y-dy/drag.scale};
    applyView();
  });
  const endDrag=()=>{drag=null;};
  map.addEventListener('pointerup',endDrag);
  map.addEventListener('pointercancel',endDrag);
  map.setAttribute('aria-label', '서울 행정동 선택 지도');
  const paths = document.createElementNS(NS, 'g');
  const label = document.createElementNS(NS, 'text');
  label.setAttribute('class', 'map-label');
  label.setAttribute('aria-hidden', 'true');
  const shapes = new Map(data.shapes.map(shape => [shape.code, shape]));
  let current = data.selected;
  let activePath = null;

  function showLabel(shape) {
    label.textContent = shape?.dong ?? '';
    if (shape) {
      label.setAttribute('x', shape.label[0]);
      label.setAttribute('y', shape.label[1]);
    }
  }
  function select(code) {
    if (!shapes.has(code)) return;
    activePath?.classList.remove('active');
    activePath = [...paths.children].find(path => path.dataset.code === code);
    activePath?.classList.add('active');
    activePath?.parentNode.append(activePath);
    current = code;
    showLabel(shapes.get(code));
    setTriggerValue('pick', code);
  }
  for (const shape of data.shapes) {
    const path = document.createElementNS(NS, 'path');
    path.dataset.code = shape.code;
    path.setAttribute('class','dong');
    path.setAttribute('d',shape.path);
    path.setAttribute('fill',shape.color);
    path.dataset.score = shape.score == null ? '' : String(shape.score);
    path.setAttribute('role','button');
    path.setAttribute('tabindex','0');
    const scoreText=shape.score == null ? '계산 불가' : shape.score.toFixed(1)+'점';
    path.setAttribute('aria-label',shape.gu+' '+shape.dong+' · 종합 적합도 '+scoreText);
    const tooltip=document.createElementNS(NS,'title');
    tooltip.textContent=shape.gu+' '+shape.dong+' · 종합 적합도 '+scoreText;
    path.append(tooltip);
    const enter = () => { path.classList.add('hover'); showLabel(shape); };
    const leave = () => { path.classList.remove('hover'); showLabel(shapes.get(current)); };
    path.addEventListener('pointerenter',enter);
    path.addEventListener('pointerleave',leave);
    path.addEventListener('focus',enter);
    path.addEventListener('blur',leave);
    path.addEventListener('click',() => { if (!dragged) select(shape.code); });
    path.addEventListener('keydown',event => {
      if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(shape.code); }
    });
    paths.append(path);
    if (shape.code === current) activePath = path;
  }
  if (activePath) { activePath.classList.add('active'); paths.append(activePath); }
  showLabel(shapes.get(current));
  map.append(paths,label);
  shell.append(map);
  const controls=element('div','map-controls');
  for (const [text,title,action] of [
    ['＋','지도 확대',()=>zoom(.8)],
    ['−','지도 축소',()=>zoom(1.25)],
    ['전체 보기','지도 처음 크기로',()=>{view={x:0,y:0,w:720,h:440};applyView();}],
  ]) {
    const button=element('button','',text);
    button.type='button'; button.title=title; button.setAttribute('aria-label',title);
    button.onclick=action; controls.append(button);
  }
  shell.append(controls);
  const scale=element('div','score-legend');
  scale.append(element('div','','현재 중요도를 적용한 종합 적합도'));
  const weightLabels={rent:'주거비',crime:'낮은 범죄율',transport:'교통',facilities:'편의시설'};
  const weightText=Object.entries(data.weights??{}).map(([key,value])=>(weightLabels[key]??key)+' '+value).join(' · ');
  if(weightText) scale.append(element('div','applied-weights','적용 중요도: '+weightText));
  const ramp=element('div','score-ramp');
  if(data.palette?.length) ramp.style.background='linear-gradient(90deg,'+data.palette.join(',')+')';
  scale.append(ramp);
  const marks=element('div','score-marks');
  ['낮음 0점','중간 50점','높음 100점'].forEach(text=>marks.append(element('span','',text)));
  scale.append(marks);
  const missing=element('div','score-missing','회색: 자료 부족 또는 중요도 모두 0');
  scale.append(missing);
  shell.append(scale);
  const tools = element('div','tools');
  if (data.top.length) tools.append(element('strong','','추천 상위 3곳'));
  for (const code of data.top) {
    const button = element('button','top-link',shapes.get(code).dong);
    button.onclick = () => select(code);
    tools.append(button);
  }
  const toggle = element('button','search-toggle','동 이름으로 검색');
  toggle.setAttribute('aria-expanded',String(wasOpen));
  const popup = element('div','popover'); popup.hidden = !wasOpen;
  const input = element('input'); input.type='search'; input.value=oldQuery;
  input.placeholder='예: 3동, 강남, ㄱ'; input.setAttribute('aria-label','구 또는 동 이름 검색');
  const results = element('div','results');
  const collator = new Intl.Collator('ko', {numeric:true});
  const names = [...shapes.values()].sort((a,b) => collator.compare(a.gu+' '+a.dong,b.gu+' '+b.dong));
  function renderResults() {
    results.replaceChildren();
    const query = input.value.trim();
    if (!query) { results.append(element('div','hint','구 또는 동 이름을 입력하세요.')); return; }
    for (const shape of names.filter(x => matches(x.gu+' '+x.dong,query))) {
      const row = element('button','',shape.gu+' '+shape.dong);
      row.onclick = () => { popup.hidden=true; toggle.setAttribute('aria-expanded','false'); select(shape.code); };
      results.append(row);
    }
    if (!results.children.length) results.append(element('div','hint','일치하는 동이 없습니다.'));
  }
  toggle.onclick = () => {
    popup.hidden = !popup.hidden;
    toggle.setAttribute('aria-expanded',String(!popup.hidden));
    if (!popup.hidden) input.focus();
  };
  input.addEventListener('input',renderResults);
  popup.addEventListener('keydown',event => {
    if (event.key === 'Escape') { popup.hidden=true; toggle.setAttribute('aria-expanded','false'); toggle.focus(); }
  });
  renderResults();
  popup.append(input,results);
  tools.append(toggle);
  shell.append(tools,popup);
  root.replaceChildren(shell);
}
