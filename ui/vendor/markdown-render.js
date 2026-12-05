/* App-owned Markdown rendering. Marked is vendored; HTML and URLs are allowlisted. */
(() => {
  const escape = text => String(text ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const safeURL = value => /^(https?:|mailto:|#)/i.test(String(value).trim()) ? String(value).trim() : '';
  const renderer = new marked.Renderer();
  renderer.html = token => escape(token.text);
  renderer.image = token => {
    const href=safeURL(token.href);
    return href ? `<a href="${escape(href)}">${escape(token.text || '图片')} ↗</a>` : escape(token.text);
  };
  const allowed = new Set('P BR STRONG EM DEL S CODE PRE BLOCKQUOTE UL OL LI H1 H2 H3 H4 H5 H6 HR TABLE THEAD TBODY TR TH TD A SPAN INPUT'.split(' '));
  window.renderMarkdown = value => {
    const doc = new DOMParser().parseFromString(marked.parse(String(value ?? ''),{gfm:true,breaks:false,renderer}), 'text/html');
    const copy = node => {
      if(node.nodeType===Node.TEXT_NODE) return document.createTextNode(node.textContent);
      if(node.nodeType!==Node.ELEMENT_NODE) return document.createTextNode('');
      if(!allowed.has(node.tagName)) return document.createTextNode(node.textContent);
      const clean=document.createElement(node.tagName.toLowerCase());
      if(node.tagName==='A') {
        const href=safeURL(node.getAttribute('href')||'');
        if(href){clean.href=href;clean.target='_blank';clean.rel='noopener noreferrer';}
      }
      if(node.tagName==='INPUT'){clean.type='checkbox';clean.disabled=true;clean.checked=node.hasAttribute('checked');}
      if(node.tagName==='OL' && /^\d+$/.test(node.getAttribute('start')||''))clean.start=Number(node.getAttribute('start'));
      if(node.tagName==='CODE' && /^language-[\w-]+$/.test(node.className))clean.className=node.className;
      node.childNodes.forEach(child=>clean.append(copy(child)));
      return clean;
    };
    const container=document.createElement('div');
    doc.body.childNodes.forEach(node=>container.append(copy(node)));
    return container.innerHTML;
  };
})();
