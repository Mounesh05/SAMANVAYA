import { useEffect, useRef } from 'react';

/** Dialog keyboard behaviour: focus moves in, Tab stays in, Escape closes, focus returns to the opener. */
export function useDialogFocus(isOpen, onClose, initialFocus = 'button') {
  const dialog = useRef(null);
  useEffect(() => {
    if (!isOpen) return;
    const opener = document.activeElement;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    if (!dialog.current.contains(document.activeElement)) {
      dialog.current.querySelector(initialFocus)?.focus();
    }
    return () => {
      document.body.style.overflow = previousOverflow;
      if (opener?.isConnected) opener.focus();
    };
  }, [isOpen, initialFocus]);

  function onKeyDown(event) {
    if (event.key === 'Escape') {
      event.stopPropagation();
      onClose();
    }
    if (event.key !== 'Tab') return;
    const controls = Array.from(dialog.current.querySelectorAll(
      'button, a[href], input:not([type="hidden"]), select, textarea, summary, [tabindex]'
    )).filter((control) => control.tabIndex >= 0 && !control.matches(':disabled')
      && !control.closest('[hidden], [inert], [aria-hidden="true"]')
      && (control.closest('details:not([open])') == null || control.tagName === 'SUMMARY'));
    const first = controls[0];
    const last = controls.at(-1);
    if (event.shiftKey ? document.activeElement === first : document.activeElement === last) {
      event.preventDefault();
      (event.shiftKey ? last : first)?.focus();
    }
  }

  return { ref: dialog, onKeyDown };
}
