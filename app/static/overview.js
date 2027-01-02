'use strict';
window.OverviewUI = (()=>{
  const el=id=>document.getElementById(id);
  const fields=[...document.querySelectorAll('[data-plot]')];
  const metrics=[...document.querySelectorAll('[data-metric]')];
  const period=el('overview-period'), chart=el('trend-chart'), tip=el('plot-tip');
  const fmt=new Intl.NumberFormat('ru-RU');
  const dateFormat=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'short',timeZone:'UTC'});
  const headerFormat=new Intl.DateTimeFormat('ru-RU',{weekday:'long',day:'numeric',month:'long',timeZone:'UTC'});
  const day=value=>dateFormat.format(new Date(value.date)).replace('.','');
  let data, generation=0, controller, api, index=-1;
  const svg=(name,attrs,text='')=>{
    const item=document.createElementNS('http://www.w3.org/2000/svg',name);
    for(const [key,val] of Object.entries(attrs)) item.setAttribute(key,val);
    if(text)item.textContent=text;
    return item;
  };

  function draw(){
    tip.hidden=true;
    index=-1;
    chart.replaceChildren();
    if(!data)return;
    const series=data.series;
    const active=fields.filter(b=>b.getAttribute('aria-pressed')==='true');
    const max=Math.max(...series.flatMap(d=>active.map(b=>d[b.dataset.plot])));
    const unit=10**Math.floor(Math.log10(Math.max(1,max/4)));
    const step=Math.ceil(max/4/unit)*unit || 1;
    const width=Math.max(chart.clientWidth,220), height=Math.max(chart.clientHeight,140);
    chart.setAttribute('viewBox','0 0 '+width+' '+height);
    const left=String(4*step).length*8+13, bottom=height-27;
    const x=i=>left+(width-left-20)*i/(series.length-1);
    const y=n=>bottom-(bottom-12)*n/(4*step);
    const number=n=>n>=100000?Math.round(n/1000)+'к':fmt.format(n);
    for(let i=0;i<5;i++){
      const row=y(i*step);
      chart.append(svg('path',{d:'M'+left+' '+row+'H'+(width-16),class:'gridline'}));
      chart.append(svg('text',{x:left-10,y:row+4,'text-anchor':'end'},number(i*step)));
    }
    const marks=Math.min(width<370?4:7,series.length);
    for(let i=0;i<marks;i++){
      const j=Math.round(i*(series.length-1)/(marks-1));
      chart.append(svg('text',{x:x(j),y:height-3,'text-anchor':'middle'},day(series[j])));
    }
    const svgDefs=svg('defs',{});
    chart.append(svgDefs);
    for(const button of active){
      const key=button.dataset.plot;
      if(!data.totals[key])continue;
      const paint=svg('linearGradient',{id:'shade-'+key,x1:0,x2:0,y1:0,y2:1,'data-series':key});
      paint.append(svg('stop',{offset:'0%', 'stop-color':'currentColor','stop-opacity':.18}),
                   svg('stop',{offset:'100%', 'stop-color':'currentColor','stop-opacity':0}));
      svgDefs.append(paint);
      const points=series.map((d,i)=>[x(i),y(d[key])]);
      // A horizontal tangent at each sample keeps every peak inside the observed range.
      let path='M'+points[0].join(' ');
      for(let i=1;i<points.length;i++){
        const [px,py]=points[i-1],[cx,cy]=points[i],w=(cx-px)*.37;
        path+='C'+[px+w,py,cx-w,cy,cx,cy].join(' ');
      }
      chart.append(svg('path',{d:path+'V'+bottom+'H'+left+'Z',fill:'url(#shade-'+key+')'}));
      chart.append(svg('path',{d:path,'data-series':key,fill:'none',stroke:'currentColor','stroke-width':2.2,'stroke-linecap':'round'}));
    }
    el('plot-state').textContent=max?'':'За этот период нет активности';
    chart.setAttribute('tabindex',max?'0':'-1');
    chart.setAttribute('aria-label','Активность по дням. Стрелки вправо и влево переключают даты.');
    const cursor=svg('g',{visibility:'hidden'});
    chart.append(cursor);
    function select(i){
      if(!max || !data)return;
      index=Math.max(0,Math.min(series.length-1,i));
      const d=series[index], cx=x(index);
      cursor.replaceChildren(svg('path',{d:'M'+cx+' 7V'+bottom,class:'cursor-line'}));
      cursor.setAttribute('visibility','visible');
      const date=document.createElement('strong');
      date.textContent=day(d);
      tip.replaceChildren(date);
      for(const field of active){
        const name=field.dataset.plot;
        cursor.append(svg('circle',{cx,cy:y(d[name]),r:4.2,fill:'currentColor','data-series':name}));
        const row=document.createElement('div'), count=document.createElement('b');
        row.dataset.series=name;
        count.textContent=fmt.format(d[name]);
        row.append(field.firstChild.textContent,count);
        tip.append(row);
      }
      tip.hidden=false;
      tip.style.left=Math.max(0,Math.min(width-tip.offsetWidth,cx+tip.offsetWidth+15>width?cx-tip.offsetWidth-12:cx+12))+'px';
    }
    const hide=()=>{cursor.setAttribute('visibility','hidden');tip.hidden=true;};
    chart.onpointermove=event=>select(Math.round((event.clientX-chart.getBoundingClientRect().left-left)/(x(1)-left)));
    chart.onpointerdown=chart.onpointermove;
    chart.onpointerleave=chart.onblur=hide;
    chart.onfocus=()=>select(index<0?series.length-1:index);
    chart.onkeydown=e=>{
      if(e.key==='Escape')hide();
      if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){
        e.preventDefault();
        select(({Home:0,End:series.length-1,ArrowLeft:index-1,ArrowRight:index+1})[e.key]);
      }
    };
  }
  function reset(){
    generation++;
    controller?.abort();
    data=null;
    chart.onkeydown=chart.onpointermove=chart.onpointerdown=chart.onfocus=chart.onblur=chart.onpointerleave=null;
    draw();
    el('overview-date').lastElementChild.textContent='';
    el('retry-stats').hidden=true;
    el('plot-state').textContent='Загружаем данные…';
    tip.replaceChildren();
    for(const item of metrics)item.textContent='—';
    for(const field of fields)field.lastElementChild.textContent='—';
  }
  async function load(){
    reset();
    controller=new AbortController();
    const ticket=generation;
    try{
      const payload=await (await api('overview?days='+period.value,'GET',undefined,{signal:controller.signal})).json();
      if(ticket!==generation)return;
      data=payload;
      const heading=headerFormat.format(new Date(data.series.at(-1).date));
      el('overview-date').lastElementChild.textContent=heading[0].toUpperCase()+heading.slice(1);
      for(const item of metrics)item.textContent=fmt.format(data.counts[item.dataset.metric]);
      for(const field of fields)field.lastElementChild.textContent=fmt.format(data.totals[field.dataset.plot]);
      draw();
    }catch{
      if(ticket!==generation)return;
      reset();
      el('plot-state').textContent='Не удалось загрузить статистику';
      el('retry-stats').hidden=false;
    }
  }

  function navigation(showTab,tabs){
    const space=el('workspace'), toggle=el('toggle-rail');
    function fold(collapse){
      space.classList.toggle('compact',collapse);
      toggle.setAttribute('aria-expanded',String(!collapse));
      toggle.title=collapse?'Развернуть меню':'Свернуть меню';
      toggle.setAttribute('aria-label',toggle.title);
      for(const button of tabs){
        if(collapse)button.title=button.textContent;
        else button.removeAttribute('title');
      }
    }
    try{fold(localStorage.getItem('max-compact')==='1');}catch{}
    toggle.onclick=()=>{
      fold(!space.classList.contains('compact'));
      try{localStorage.setItem('max-compact',space.classList.contains('compact')?'1':'0');}catch{}
    };
    const dialog=el('finder'), search=el('find-text'), list=el('find-items');
    function open(){
      search.value='';
      filter();
      dialog.showModal();
      search.focus();
    }
    function filter(){
      const value=search.value.toLowerCase().trim();
      list.replaceChildren();
      for(const tab of tabs){
        const name=tab.dataset.tab;
        const aliases={connect:'главная подключение max qr статистика',editor:'новое сообщение отправить',
          saved:'сохранённые расписание',admin:'пользователи ссылки',news:'парсер yandexgpt', 'ai-chat':'ollama gpt чат'};
        if(tab.hidden || !(tab.textContent+' '+(aliases[name]||'')).toLowerCase().includes(value))continue;
        const item=document.createElement('button');
        item.type='button';
        item.append(tab.querySelector('svg').cloneNode(true),tab.textContent);
        item.onclick=()=>{
          dialog.close();
          if(!tab.hidden){showTab(name);tab.focus({preventScroll:true});}
        };
        list.append(item);
      }
      if(!list.children.length)list.textContent='Разделов не найдено';
      list.scrollTop=0;
    }
    dialog.addEventListener('keydown',e=>{
      const choices=[...list.children],i=choices.indexOf(document.activeElement);
      if(e.key==='Escape'){e.preventDefault();dialog.close();return;}
      if(!choices.length)return;
      if(e.key==='Enter' && e.target===search){e.preventDefault();choices[0].click();}
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){
        e.preventDefault();
        const target=e.key==='ArrowDown'?i+1:(i<0?choices.length-1:i-1);
        (choices[target]||search).focus();
      }
    });
    search.oninput=filter;
    el('close-finder').onclick=()=>dialog.close();
    dialog.onclick=e=>{if(e.target===dialog)dialog.close();};
    el('nav-search').onclick=el('more-tabs').onclick=open;
    document.addEventListener('keydown',e=>{
      if((e.ctrlKey||e.metaKey) && e.code==='KeyK' && !space.hidden && !document.querySelector('dialog[open]')){
        e.preventDefault();open();
      }
    });
    if(window.matchMedia){
      const mobile=matchMedia('(max-width:980px)');
      const axis=()=>el('navigation').setAttribute('aria-orientation',mobile.matches?'horizontal':'vertical');
      mobile.addEventListener?.('change',axis);axis();
    }
  }
  const session=el('session-pop'), triggers=[el('session-toggle'),el('session-more')];
  function sessionOpen(show){
    session.hidden=!show;
    for(const button of triggers) button.setAttribute('aria-expanded',String(show));
  }
  function init(env){
    api=env.api;
    navigation(env.showTab,env.tabs);
    for(const btn of triggers)btn.onclick=()=>sessionOpen(session.hidden);
    document.addEventListener('click',e=>{
      if(!session.hidden && !triggers.some(btn=>btn.contains(e.target)))sessionOpen(false);
    });
    document.addEventListener('keydown',e=>{
      if(e.key==='Escape' && !session.hidden){
        sessionOpen(false);triggers.find(button=>!button.hidden)?.focus();
      }
    });
    for(const field of fields)field.onclick=()=>{
      const pressed=field.getAttribute('aria-pressed')==='true';
      if(pressed && fields.filter(x=>x.getAttribute('aria-pressed')==='true').length===1)return;
      field.setAttribute('aria-pressed',String(!pressed));draw();
    };
    document.querySelectorAll('[data-jump]').forEach(btn=>btn.onclick=()=>env.showTab(btn.dataset.jump));
    period.onchange=el('retry-stats').onclick=load;
    if(window.ResizeObserver)new ResizeObserver(()=>{if(data && chart.clientWidth)draw();}).observe(chart);
    reset();
  }
  function enter(name){
    sessionOpen(false);
    if(name==='connect')load();
    else reset();
  }
  return {init,enter};
})();
