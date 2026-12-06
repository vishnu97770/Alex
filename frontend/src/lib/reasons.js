/** Why the clinic calls a patient. Mirrors REASONS in backend/app/services/followup_prompt.py (same codes, same order). */
export const REASONS = [
  {
    value: 'appointment_reminder',
    label: 'Appointment reminder',
    hint: 'Reminds the patient of an upcoming appointment and asks them to confirm.',
  },
  {
    value: 'missed_appointment',
    label: 'Missed appointment',
    hint: 'Checks in kindly after a missed appointment and offers a new one.',
  },
  {
    value: 'post_visit_followup',
    label: 'Follow-up after a visit',
    hint: 'Asks how the patient is doing after a visit, procedure or hospital stay.',
  },
  {
    value: 'test_results',
    label: 'Test results ready',
    hint: 'Says results are ready and arranges a visit or a call with the doctor. Never shares the results.',
  },
  {
    value: 'medication_refill',
    label: 'Medicine refill reminder',
    hint: 'Reminds the patient that a prescription is due for renewal.',
  },
  {
    value: 'preventive_care',
    label: 'Check-up or vaccination due',
    hint: 'Invites the patient to book a check-up, vaccination or screening they are due for.',
  },
  {
    value: 'other',
    label: 'Other',
    hint: 'Describe in the call context why the clinic is calling.',
  },
]

/** Reasons whose calls need an appointment date / the clinic's notes (the server checks the same). */
export const DATE_REQUIRED = new Set(['appointment_reminder'])
export const CONTEXT_REQUIRED = new Set(['other'])

export const reasonLabel = (value) => REASONS.find((r) => r.value === value)?.label ?? null

/** "2026-12-09" (+ "16:45") -> "9 Dec 2026, 4:45 pm" in the user's locale; the input unchanged if not a date. */
export function formatAppointment(isoDate, time = '') {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate ?? '')
  if (!m) return isoDate ?? ''
  const t = /^(\d{2}):(\d{2})$/.exec(time ?? '')
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), t ? Number(t[1]) : 0, t ? Number(t[2]) : 0)
  const day = d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
  return t ? `${day}, ${d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}` : day
}
