  toggleSel(id) {
    this.setState(s => {
      if (s.sel.indexOf(id) !== -1) return { sel: s.sel.filter(x => x !== id), swapNote: '' };
      const line = String(id).split(':')[0];
      const same = s.sel.filter(x => x.split(':')[0] === line);
      if (s.sel.length && same.length === 0) {
        return { sel: [id], swapNote: 'Comparison works within one line type, so the earlier selection was cleared.' };
      }
      const base = same.length >= this.maxSlots() ? s.sel.filter(x => x !== same[0]) : s.sel;
      return { sel: base.concat([id]), swapNote: '' };
    });
  }

  setTree(k, v) {
    this.setState(s => {
      const cur = Object.assign({}, s.tree || {});
      TREE_ALL.slice(TREE_ALL.indexOf(k)).forEach(x => { cur[x] = ''; });
      cur[k] = v;
      return { tree: cur };
    });
  }

