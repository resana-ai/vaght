/**
 * The embed script (about 1.5 KB, no dependencies): put
 * ``<script async src="https://vaght…/embed.js" data-vaght="emb_…"></script>`` where the booking
 * widget should appear. It adds an iframe that grows with its content.
 */
const SCRIPT = `(function(){
  var s=document.currentScript||document.querySelector('script[data-vaght]');
  if(!s)return;var id=s.getAttribute('data-vaght');if(!id)return;
  var base=new URL(s.src).origin;
  var f=document.createElement('iframe');
  var q=[];['lang','theme','accent','hide-header'].forEach(function(k){var v=s.getAttribute('data-'+k);if(v)q.push(k.replace('-','_')+'='+encodeURIComponent(v));});
  f.src=base+'/embed/'+id+(q.length?'?'+q.join('&'):'');
  f.title='Vaght';f.loading='lazy';f.style.cssText='width:100%;border:0;min-height:520px;color-scheme:normal';
  f.setAttribute('allow','clipboard-write');
  s.parentNode.insertBefore(f,s);
  addEventListener('message',function(e){
    if(e.origin!==base||!e.data||e.data.type!=='vaght:height'||e.data.id!==id)return;
    f.style.height=Math.max(320,Math.min(4000,e.data.height))+'px';
  });
})();
`;

export function GET() {
  return new Response(SCRIPT, {
    headers: { "content-type": "text/javascript; charset=utf-8", "cache-control": "public, max-age=3600" },
  });
}
