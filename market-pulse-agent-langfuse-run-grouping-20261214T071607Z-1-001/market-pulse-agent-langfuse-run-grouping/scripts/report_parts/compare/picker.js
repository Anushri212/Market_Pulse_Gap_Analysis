    // ---- product catalogue: one portfolio across line types, browsed by a filter tree or name search
    const allP = catAllProducts();
    const catAll = catLines();
    const catAvail = catAll.filter(l => !l.missing);
    const ptab = this.state.ptab || 'competitor';
    const kindOf = ptab === 'omantel' ? 'omantel' : 'competitor';
    const levels = TREE_LEVELS[kindOf];
    const tsel = this.state.tree || {};
    const base = allP.filter(p => p.kind === kindOf);
    const treeRowsOf = (i, pool, depth) => {
      if (i >= levels.length) return [];
      const k = levels[i];
      const counts = {};
      pool.forEach(p => { const v = treeVal(p, k); counts[v] = (counts[v] || 0) + 1; });
      const vals = Object.keys(counts).sort((a, b) => counts[b] - counts[a] || a.localeCompare(b));
      let out = [{
        label: TREE_TITLE[k], count: '', size: 10, weight: '600', fg: 'var(--ink-400)', caps: 'uppercase', track: '0.04em',
        bg: 'transparent', edge: 'transparent', pillBg: 'transparent', pad: 12 + depth * 16, cursor: 'default', toggle: () => {},
        icon: '', iconShow: 'none', iconBg: 'transparent', iconFg: 'transparent', iconBorder: 'transparent'
      }];
      vals.forEach(v => {
        const on = tsel[k] === v;
        out.push({
          label: treeLabel(k, v), count: String(counts[v]), size: 12, weight: on ? '600' : '400',
          fg: on ? 'var(--primary-600)' : 'var(--ink-900)', caps: 'none', track: '0',
          bg: on ? 'var(--primary-50)' : 'transparent', edge: on ? 'var(--primary-500)' : 'transparent',
          pillBg: on ? 'var(--primary-50)' : 'var(--surface-100)', pad: 12 + depth * 16, cursor: 'pointer',
          toggle: () => this.setTree(k, on ? '' : v),
          // + opens the next level, − closes it; the last level shows a tick when picked
          icon: i < levels.length - 1 ? (on ? '−' : '+') : (on ? '✓' : ''), iconShow: 'inline-flex',
          iconBg: on ? 'var(--primary-500)' : 'var(--surface-0)', iconFg: on ? '#fff' : 'var(--ink-600)',
          iconBorder: on ? 'var(--primary-500)' : 'var(--line-200)'
        });
        if (on) out = out.concat(treeRowsOf(i + 1, pool.filter(p => treeVal(p, k) === v), depth + 1));
      });
      return out;
    };
    const treeRows = ptab === 'search' ? [] : treeRowsOf(0, base, 0);
    const tabPool = base.filter(p => levels.every(k => !tsel[k] || treeVal(p, k) === tsel[k]));
    const chipList = TREE_ALL.filter(k => tsel[k]).map(k => {
      const off = levels.indexOf(k) === -1;
      return {
        label: TREE_TITLE[k] + ': ' + treeLabel(k, tsel[k]) + (off ? ' (competitor tab only)' : ''),
        bg: off ? 'var(--surface-100)' : 'var(--primary-50)', fg: off ? 'var(--ink-600)' : 'var(--primary-600)',
        border: off ? 'var(--line-200)' : 'var(--primary-200)',
        clear: () => this.setTree(k, '')
      };
    });

    const cqText = String(this.state.cq || '').trim().toLowerCase();
    const tokens = cqText.split(/\s+/).filter(Boolean);
    const wordsOf = p => p.plan.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    const hitsOf = p => { const w = wordsOf(p); return tokens.filter(t => w.some(x => x.indexOf(t) === 0)).length; };
    let listItems;
    if (ptab === 'search') {
      if (!tokens.length) listItems = [];
      else {
        const exact = allP.filter(p => hitsOf(p) === tokens.length).sort(byOperatorThenName);
        const similar = allP.filter(p => { const h = hitsOf(p); return h > 0 && h < tokens.length; })
          .sort((a, b) => hitsOf(b) - hitsOf(a) || byOperatorThenName(a, b)).slice(0, 200);
        listItems = exact.map(p => ({ p: p, tag: 'Match' })).concat(similar.map(p => ({ p: p, tag: 'Similar' })));
      }
    } else listItems = tabPool.map(p => ({ p: p, tag: '' }));

    const selAll = this.state.sel || [];
    const pickerRows = listItems.map(x => {
      const p = x.p;
      const on = selAll.indexOf(p.id) !== -1;
      return {
        plan: p.plan, meta: p.lineLabel + ' · ' + p.meta, tag: x.tag,
        tagBg: x.tag === 'Match' ? 'var(--primary-50)' : x.tag === 'Similar' ? 'var(--alert-bg)' : 'transparent',
        tagFg: x.tag === 'Match' ? 'var(--primary-600)' : '#A05C00',
        mark: on ? '✓' : '', bg: on ? 'var(--primary-50)' : 'var(--surface-0)',
        boxBg: on ? 'var(--primary-500)' : 'var(--surface-0)', boxBorder: on ? 'var(--primary-500)' : 'var(--line-200)',
        bar: opColor(p.operator),
        toggle: () => this.toggleSel(p.id)
      };
    });
    const pickerCount = ptab === 'search'
      ? (tokens.length ? listItems.length + ' matching products' : 'Name search')
      : listItems.length + ' of ' + base.length + ' ' + (kindOf === 'omantel' ? 'Omantel' : 'competitor') + ' products';
    const pickerNoneMsg = ptab === 'search'
      ? (tokens.length ? 'No product name contains these words. Try a shorter part of the name.' : 'Type part of a product name, e.g. Hayyak, RED or Daily.')
      : 'Nothing under this branch. Reset the path or pick another value.';

    // ---- selection and comparison: products from one line type at a time
    const selEnts = selAll.map(id => allP.find(p => p.id === id)).filter(Boolean);
    const tline = selEnts.length ? catAll.find(l => l.key === selEnts[0].line) : null;
    const rolesOf = (tline && tline.roles) || {};
    const cviewDiff = this.state.cview === 'diff';
    const compareCols = selEnts.map(p => ({
      brand: opColor(p.operator), plan: p.plan, meta: p.lineLabel + ' · ' + p.meta, remove: () => this.toggleSel(p.id)
    }));
    // 'none' markers (blank, 0, 0-None, None, No) mean the attribute does not apply to that product
    const isNoneVal = v => catBlank(v) || /^(0|0-none|none|no)$/i.test(String(v).trim());
    const compareGroups = selEnts.length ? (tline.groups || []).map(title => {
      const rows = (tline.columns || []).filter(c => c.group === title && c.key !== rolesOf.operator && c.key !== rolesOf.name).map(c => {
        const keys = selEnts.map(p => isNoneVal(p.raw[c.key]) ? '' : String(p.raw[c.key]).trim().toLowerCase());
        if (keys.every(k => k === '')) return null;
        const differs = new Set(keys).size > 1;
        if (cviewDiff && !differs) return null;
        return {
          label: c.label,
          dot: differs ? 'var(--orange-500)' : 'transparent',
          dotTitle: differs ? 'Differs between the selected products' : 'Same across the selected products',
          cells: selEnts.map(p => {
            const v = p.raw[c.key];
            const none = isNoneVal(v);
            return { value: none ? 'Not listed' : catText(c, v), sub: '', bg: 'var(--surface-0)', fg: none ? 'var(--ink-400)' : 'var(--ink-900)', weight: '400' };
          })
        };
      }).filter(Boolean);
      return rows.length ? { title: title, rows: rows } : null;
    }).filter(Boolean) : [];
    const compareFootnote = !selEnts.length ? '' : selEnts.length === 1
      ? 'Add at least one more product of the same line type to compare side by side.'
      : cviewDiff
        ? (compareGroups.length ? 'Only attributes whose value differs between the selected products are shown.' : 'The selected products list the same details for every attribute.')
        : 'Every attribute listed in the catalogue for these products. Attributes empty for all selected products are hidden. Orange dots mark attributes where the products differ.';
    const catHeaderNote = catAvail.map(l => l.label + ' · ' + catProducts(l).length + ' products').join('  |  ');
    const tabCount = k => allP.filter(p => p.kind === k).length;

