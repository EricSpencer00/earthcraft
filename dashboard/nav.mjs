// The site nav folds into a Menu button on narrow screens (style.css, max-width 600px).
const toggle=document.getElementById('menu-toggle'),nav=document.getElementById('main-nav');
const set=open=>{toggle.setAttribute('aria-expanded',String(open));document.body.dataset.menu=open?'open':'closed';};
toggle.addEventListener('click',()=>set(toggle.getAttribute('aria-expanded')!=='true'));
nav.addEventListener('click',event=>{if(event.target.closest('a,button'))set(false);});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&document.body.dataset.menu==='open'){set(false);toggle.focus();}});
