// Helpers for a single use_figma call. No file keys, layer IDs, or user data.
function maketKit() {
  const fonts = new Map(), components = new Map(), mains = new Map()
  function once(map, key, get) {
    if (!map.has(key)) map.set(key, get())
    return map.get(key)
  }
  function component(key) {
    return once(components, key, async () => {
      const c = await figma.importComponentByKeyAsync(key)
      if (!c || !c.remote || c.key !== key) throw Error('Refresh component key ' + key)
      return c
    })
  }
  function main(n) {
    return once(mains, n.id, () => n.getMainComponentAsync())
  }
  async function loadFonts(root) {
    const texts = root.type === 'TEXT' ? [root] : root.findAllWithCriteria({types:['TEXT']})
    for (const n of texts) {
      const names = n.characters ? n.getRangeAllFontNames(0, n.characters.length) : [n.fontName]
      for (const f of names) if (f && f !== figma.mixed) {
        once(fonts, f.family + '\n' + f.style, () => figma.loadFontAsync(f))
      }
    }
    await Promise.all([...fonts.values()])
  }
  // Inspect only the selected subtree. Scroll viewports may intentionally clip columns.
  function audit(root) {
    const errors = [], instances = [], texts = []
    function visit(n, clips, inside) {
      if (!n.visible || n.opacity === 0) return
      const box = n.absoluteBoundingBox
      if (n.type === 'INSTANCE') instances.push(n.id)
      if (n.type === 'TEXT') {
        texts.push(n.id)
        if (!inside && !n.textStyleId) errors.push(['textStyle',n.id])
        if (n.characters && n.width < 1) errors.push(['textWidth',n.id])
      }
      if (n.type === 'VECTOR' || n.type === 'INSTANCE' && n.width <= 44 && n.height <= 44) {
        const ink = n.type === 'VECTOR' && n.absoluteRenderBounds
        const b = ink && box ? {
          x:Math.min(ink.x,box.x), y:Math.min(ink.y,box.y),
          width:Math.max(ink.x+ink.width,box.x+box.width)-Math.min(ink.x,box.x),
          height:Math.max(ink.y+ink.height,box.y+box.height)-Math.min(ink.y,box.y)
        } : box
        if (b) for (const [id,r] of clips) {
          if (b.x < r.x-.5 || b.y < r.y-.5 || b.x+b.width > r.x+r.width+.5 || b.y+b.height > r.y+r.height+.5) {
            errors.push(['clip',n.id,id])
            break
          }
        }
      }
      const next = n.clipsContent && box ? [...clips,[n.id,box]] : clips
      if (n.children) for (const child of n.children) visit(child,next,inside || n.type === 'INSTANCE')
    }
    visit(root,[],false)
    return {instances:instances.length,texts:texts.length,errors}
  }
  return {component,main,loadFonts,audit}
}

// Published collapsed menus and regular Gravity-UI Icons. Recheck on library changes.
const maketMenus = {
  'MySQL': 'aae89f3ceea7679b77f60f85d86ed83f28905465',
  'ClickHouse': 'e722b8d46271db4f9a7232d606fb705ae0414652',
  'PostgreSQL': 'dba180e32f98880e101fb194b483d13011fdfcd8'
}
const maketIcons = {
  'cloud':'c3d20b878ab65e91d1c6a90f090d80b23e361c54',
  'house':'f65ffe2f1f9ac675501a425a3f39933c28a1ee53',
  'credit-card':'1721a20c1b299482cf5c9e7ce8ca5c59ae78d67d',
  'book-open':'8934ad63601f404753781d533ae39e7b4fdbd23d',
  'thumbs-up':'e9b590eca18bf502c0e2ca3eeb45495b2abf1770'
}

// Narrow recipe: previously verified 1280 × 720 cluster list, all rows Alive.
// Supply a reviewed, editable matching shell in this section and all five new values.
// A mismatch is a signal to use the standard workflow, never detach an instance.
async function maketClusterList(kit, src, dest, cfg) {
  function check(test, why) { if (!test) throw Error('Template mismatch: ' + why) }
  const {service, title, rows, x, y, name} = cfg
  check(dest.type==='SECTION' && src.parent.id===dest.id && src.type==='FRAME' &&
        src.width===1280 && src.height===720 && !src.locked && src.visible,'source')
  check(Object.prototype.hasOwnProperty.call(maketMenus,service) && title.includes(service) && name,'service')
  check(rows.length>0 && rows.length<=9 && rows.every(r=>r.length===5 && r.every(v=>typeof v==='string') && r[3]==='Alive'),'data')
  check(x>=0 && y>=0 && x+1280<=dest.width && y+720<=dest.height &&
        dest.children.every(c=> c.name!==name && (c.x+c.width<=x || c.y+c.height<=y || c.x>=x+1280 || c.y>=y+720)),'occupied')
  const labels = ['Имя','Идентификатор','Описание','Доступность','Дата создания']
  const widths = [212,218,292,142,180]
  const find = (n,label) => n.children.find(c=>c.name===label)
  const parts = n => {
    const nav=find(n,'Навигация консоли'), area=find(n,'Рабочая область')
    const body=find(area,'Фильтры и таблица'), filters=find(body,'Фильтры кластеров')
    const table=find(body,'Таблица кластеров'), [data,actions]=table.children
    check(n.children.length===6 && nav.children.length===12 && nav.width===1144 &&
          filters.children[0].width===320 && table.width===1144 && data.width===1044 &&
          actions.width===100 && data.children.length>1 && data.children.length===actions.children.length,'geometry')
    check(data.children[0].children.map(c=>c.name).join('|')===
          'Имя|Идентификатор|Описание|Статус|Состояние|Зона доступности|Дата создания','columns')
    check(nav.children[5].name==='Путь к ресурсу' && ['Иконка','thumbs-up'].includes(n.children[2].name)
          && n.children[0].type==='INSTANCE' && n.children[3].name==='Заголовок','shell')
    return {nav,area,body,filters,table,data,actions}
  }
  const s=parts(src)
  const slots=[s.filters.children[0],find(src,'Действия').children[0],s.data.children[0].children[0],
               s.data.children[1].children[0],s.data.children[1].children[3]]
  const expected=['TextInput','Button','Table header','Table cell','Table cell']
  const [menu,icons,assets] = await Promise.all([
    kit.component(maketMenus[service]),
    Promise.all(Object.values(maketIcons).map(k=>kit.component(k))),
    Promise.all(slots.map(n=>kit.main(n))),
    kit.loadFonts(src)
  ])
  check(menu.width===56 && menu.name.includes(service) && menu.name.includes('Expanded=No'),'menu')
  check(assets.every((m,i)=>m && m.remote && m.parent.name===expected[i]),'components')
  check(icons.every((m,i)=>m.parent.name===Object.keys(maketIcons)[i]),'icons')
  await kit.loadFonts(menu)
  const root=src.clone()
  try {
    // Some Plugin API hosts insert clones on the current page. Coordinates below are section-local.
    if (root.parent?.id!==dest.id) dest.appendChild(root)
    root.x=x;root.y=y;root.name=name
    const {nav,body,filters,table,data,actions}=parts(root)
    const oldMenu=root.children[0], side=menu.createInstance()
    root.insertChild(0,side);side.resize(56,720);side.x=0;side.y=0;side.name='Меню '+service;oldMenu.remove()
    function swapIcon(parent,index,i) {
      const old=parent.children[index], glyph=icons[i].createInstance()
      parent.insertChild(index,glyph)
      if (old.width!==glyph.width) glyph.rescale(old.width/glyph.width)
      if (parent.layoutMode==='NONE') {glyph.x=old.x;glyph.y=old.y}
      old.remove()
    }
    swapIcon(nav,0,0);swapIcon(nav.children[5],0,1);swapIcon(nav,7,2);swapIcon(nav,10,3);swapIcon(root,2,4)
    const page=nav.children[5].findOne(c=>c.type==='TEXT' && c.characters.startsWith('Managed Service'))
    check(page,'breadcrumb')
    page.characters=title
    for (const n of filters.children.slice(1)) n.remove()
    const content = (n,value) => {
      const nodes=n.findAll(c=>c.type==='TEXT' && c.visible && !!c.characters)
      check(nodes.length===1,'text slot '+n.name)
      nodes[0].characters=value
      n.name=value
    }
    const rowHeight=41
    for(const stack of [data,actions]) {
      for(const row of stack.children.slice(2)) row.remove()
      stack.itemSpacing=0;stack.primaryAxisSizingMode='AUTO'
      for(const [i,row] of stack.children.entries()) {
        const h=i?rowHeight:47
        if(stack===data) {
          for(const cell of row.children.slice(4,6)) cell.remove()
          row.resize(1044,h)
          for(const [j,cell] of row.children.entries()) {
            cell.resize(widths[j],h)
            if(!i)content(cell,labels[j])
          }
        } else {
          row.resize(100,h)
          for(const c of row.children) {
            c.resize(c.width,h)
            c.counterAxisAlignItems='CENTER'
          }
        }
      }
    }
    for(const [i,values] of rows.entries()) {
      const row=i?data.children[1].clone():data.children[1]
      const a=i?actions.children[1].clone():actions.children[1]
      if(i){data.appendChild(row);actions.appendChild(a)}
      row.name=values[0];a.name=values[0]+' · Действия'
      row.children.forEach((c,j)=>content(c,values[j]))
    }
    table.counterAxisSizingMode='AUTO'
    body.primaryAxisSizingMode='AUTO'
    const probe=data.clone()
    try {
      const before=probe.height
      probe.appendChild(probe.children[1].clone())
      check(Math.abs(probe.height-before-rowHeight)<.5,'Auto Layout')
    } finally {probe.remove()}
    const audit=kit.audit(root)
    for (let i=0;i<=rows.length;i++) {
      const a=actions.children[i],r=data.children[i]
      if (a.y!==r.y || a.height!==r.height || r.height!==(i?rowHeight:47) ||
          r.children.some((c,j)=>c.width!==widths[j] || c.height!==r.height)) audit.errors.push(['alignment',r.id])
    }
    if (table.height!==47+rowHeight*rows.length || body.y+body.height>550) audit.errors.push(['tableHeight',table.id])
    check(root.parent?.id===dest.id && dest.children.some(c=>c.id===root.id) &&
          Math.abs(root.x-x)<.5 && Math.abs(root.y-y)<.5,'destination section')
    return {root,audit}
  } catch(e) {root.remove();throw e}
}
