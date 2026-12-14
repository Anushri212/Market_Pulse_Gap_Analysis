      addVisibleToCompare: () => {
        const ps = rows.map(r => catProductForRecord(r)).filter(Boolean);
        if (!ps.length) return;
        const line = ps[0].line;
        const ids = ps.filter(p => p.line === line).slice(0, this.maxSlots()).map(p => p.id);
        this.setState({ sel: ids, tab: 'compare', ptab: ps[0].kind === 'omantel' ? 'omantel' : 'competitor', swapNote: '' });
      },

      ptab: ptab,
      ptabItems: [
        { label: 'Competitor', value: 'competitor', count: tabCount('competitor') },
        { label: 'Omantel', value: 'omantel', count: tabCount('omantel') },
        { label: 'Name search', value: 'search' }
      ],
      setPtab: v => this.setState({ ptab: v }),
      isSearchTab: ptab === 'search',
      isTreeTab: ptab !== 'search',
      gridCols: ptab === 'search' ? '1fr' : 'minmax(260px,320px) minmax(0,1fr)',
      treeRows: treeRows,
      resetTree: () => this.setState({ tree: {} }),
      isTreeOpen: ptab !== 'search',
      chipList: chipList, hasChips: chipList.length > 0, noChips: chipList.length === 0,
      cq: this.state.cq || '', setCq: v => this.setState({ cq: v }),
      searchHint: 'Matches contain every word you type; similar products contain some of them. Omantel products are listed first.',
      catHeaderNote: catHeaderNote,
      pickerRows: pickerRows,
      pickerCount: pickerCount,
      pickerNone: pickerRows.length === 0,
      pickerNoneMsg: pickerNoneMsg,
      catMissing: catAvail.length === 0,
      catReady: catAvail.length > 0,
      catMissingTitle: 'No product catalogue loaded',
      catMissingMsg: 'The report found no prepaid, postpaid or home broadband product files (Omantel catalogue or competitor plans) to list here.',
      cview: this.state.cview || 'all', setCview: v => this.setState({ cview: v }),
      cviewItems: [{ label: 'All attributes', value: 'all' }, { label: 'Differences only', value: 'diff' }],
      showGlobalFilters: tab !== 'compare',
      selCount: selEnts.length + ' of ' + this.maxSlots() + ' selected' + (tline ? ' · ' + tline.label : ''),
      selPct: Math.round((selEnts.length / this.maxSlots()) * 100),
      hasCompareNote: !!this.state.swapNote,
      compareNote: this.state.swapNote || '',
      loading: !this.state.ready,
      clearSelection: () => this.setState({ sel: [], swapNote: '' }),
      compareCols: compareCols, compareGroups: compareGroups,
      compareSpan: compareCols.length + 1,
      compareEmpty: selEnts.length === 0, compareReady: selEnts.length > 0,
      compareFootnote: compareFootnote,
