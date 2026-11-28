for (const box of document.querySelectorAll('[data-upload-group]')) {
  const kind = box.dataset.uploadGroup;
  const select = box.querySelector('select');
  const input = box.querySelector('input');
  const add = box.querySelector('[data-add]');
  const remove = box.querySelector('[data-delete]');
  const status = box.querySelector('[role=status]');
  let selectedValue = select.value;
  const customOption = new Option('Add custom category…', 'new-category');
  if (kind === 'category') select.add(customOption, 1);
  function refresh() { remove.disabled = !select.value; }
  refresh();
  select.addEventListener('change', () => {
    if (kind === 'category' && select.value === customOption.value) {
      select.value = selectedValue;
      box.querySelector('details').open = true;
      input.focus();
    } else {
      selectedValue = select.value;
    }
    refresh();
  });
  async function change(action) {
    const name = input.value.trim();
    if (action === 'add' && !name) { input.focus(); return; }
    if (action === 'delete' && !confirm('Delete '+select.selectedOptions[0].text+' from the library?')) return;
    add.disabled = remove.disabled = select.disabled = true;
    const id = select.value;
    try {
      const res = await fetch('/admin/upload/groups/'+kind, {method:'POST',body:new URLSearchParams({action,name,id,csrf:box.closest('form').elements.csrf.value})});
      if (!res.headers.get('content-type')?.includes('application/json')) throw Error('Refresh your sign-in and try again.');
      const result = await res.json();
      if (!res.ok) throw Error(result.error || 'Could not save the change.');
      if (action === 'add') {
        if (![...select.options].some(opt=>opt.value===String(result.id))) select.add(new Option(result.name,result.id));
        select.value = String(result.id);
        input.value = '';
        status.textContent = result.name+' selected.';
      } else {
        select.selectedOptions[0].remove();
        select.value = '';
        status.textContent = 'Deleted.';
      }
    } catch (err) { status.textContent = err.message; }
    finally { selectedValue = select.value; add.disabled = select.disabled = false; refresh(); }
  }
  add.onclick = ()=>change('add');
  remove.onclick = ()=>change('delete');
  input.onkeydown = e=>{ if (e.key==='Enter') { e.preventDefault(); add.click(); } };
}
