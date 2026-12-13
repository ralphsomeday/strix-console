// Password managers (1Password, LastPass, Bitwarden, Dashlane) offer saved logins on any text field.
// Only a persona's username and secret fields (marked data-fill) are credentials; every other field opts out.
const OPT_OUT = {'data-1p-ignore': '', 'data-lpignore': 'true', 'data-bwignore': 'true', 'data-form-type': 'other'};
function mark(root) {
  for (const el of root.querySelectorAll?.('input:not([data-fill]):not([data-1p-ignore]),textarea:not([data-fill]):not([data-1p-ignore])') ?? [])
    for (const [k, v] of Object.entries(OPT_OUT)) el.setAttribute(k, v);
}
mark(document);
new MutationObserver(changes => { for (const c of changes) for (const n of c.addedNodes) if (n.nodeType === 1) { if (n.matches('input,textarea')) mark(n.parentNode); else mark(n); } })
  .observe(document.documentElement, {childList: true, subtree: true});
