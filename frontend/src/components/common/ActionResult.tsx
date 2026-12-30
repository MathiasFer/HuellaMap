export default function ActionResult({ action }: { action: { error: string; notice: string } }) {
  if (action.error) return <p className="message message-error" role="alert">{action.error}</p>
  if (action.notice) return <p className="message message-success" role="status">{action.notice}</p>
  return null
}
