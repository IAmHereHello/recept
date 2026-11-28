// No browser confirm(): Claude in Chrome gets stuck on native dialogs, so every
// "are you sure" is asked inside the page.
export function InlineConfirm({ text, confirmLabel = 'Ja, verwijder', onConfirm, onCancel }) {
  return (
    <div className="flex items-center gap-2 flex-wrap bg-red-50 border border-red-200 rounded-lg px-2 py-1.5 text-xs text-red-800" role="alertdialog">
      <span className="flex-1 min-w-0">{text}</span>
      <button onClick={onConfirm} className="bg-red-600 text-white px-2 py-1 rounded-md font-medium">{confirmLabel}</button>
      <button onClick={onCancel} className="px-2 py-1 rounded-md border border-red-200">Annuleer</button>
    </div>
  )
}
