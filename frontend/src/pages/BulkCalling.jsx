import { useState } from 'react'
import { useOutletContext } from 'react-router-dom'
import { errorMessage, usePreviewBulkCsvMutation } from '../api/api'
import { useAppDispatch, useAppSelector } from '../app/hooks'
import { forgetCsvFiles, rememberCsvFile } from '../features/bulk/files'
import { csvCleared, csvUploaded, selectCsvFiles } from '../features/bulk/slice'
import { formatAppointment, reasonLabel, REASONS } from '../lib/reasons'

export const MAX_BYTES = 1024 * 1024 // the server enforces the same limit

const SAMPLE = [
    'name,phone,reason,appointment_date,appointment_time,doctor,clinic,patient_reference,notes',
    'Ravi Kumar,+919876543210,appointment_reminder,2026-12-09,10:30,Dr. Mehta (Cardiology),Sunrise Hospital,UHID-10234,Fasting blood test: nothing to eat after 10 PM',
    'Asha Rao,+919812345678,post_visit_followup,28/11/2026,,Orthopaedics,Sunrise Hospital,UHID-10571,Prefers Hindi',
    'Meena Shah,+919811122233,preventive_care,,,,Sunrise Hospital,,Due for the annual flu vaccination',
].join('\n')

const COLUMNS = [
    { name: 'name', note: 'Name of the patient to call', required: true },
    { name: 'phone', note: 'Mobile number, with country code (e.g. +919876543210)', required: true },
    {
        name: 'reason',
        note: `Why the clinic is calling: ${REASONS.map((r) => r.value).join(', ')}. An appointment reminder if left out`,
    },
    {
        name: 'appointment_date',
        note: 'The appointment or visit: 2026-12-09 or 09/12/2026 (day first). Required for appointment reminders',
    },
    { name: 'appointment_time', note: 'For example 10:30, 16:45 or 4:45 PM' },
    { name: 'doctor', note: 'Doctor or department' },
    { name: 'clinic', note: 'Clinic or hospital the agent calls for' },
    { name: 'patient_reference', note: 'Patient ID, UHID or file number' },
    {
        name: 'notes',
        note: 'Instructions or what is due (required for the reason “other”). No diagnoses or results',
    },
]

/** Client-side checks before upload; the server re-checks everything. */
export function checkFile(file) {
    if (!/\.csv$/i.test(file.name)) return 'Please choose a .csv file.'
    if (file.size === 0) return 'The file is empty.'
    if (file.size > MAX_BYTES) return 'The file must be 1 MB or smaller.'
    return null
}

function downloadSample() {
    const url = URL.createObjectURL(new Blob([SAMPLE + '\n'], { type: 'text/csv' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'bulk-calling-sample.csv'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 0)
}

function PreviewTable({ result, fileName, onClear }) {
    const [onlyProblems, setOnlyProblems] = useState(false)
    const rows = onlyProblems ? result.rows.filter((r) => !r.valid || r.warnings.length > 0) : result.rows
    return (
        <section className="bulk-preview" aria-labelledby="bulk-preview-title">
            <div className="bulk-preview-head">
                <div>
                    <h2 id="bulk-preview-title">Preview</h2>
                    <p className="muted">{fileName}</p>
                </div>
                <button type="button" onClick={onClear}>
                    Choose another file
                </button>
            </div>
            <ul className="bulk-stats" aria-label="Summary">
                <li>
                    <strong>{result.total}</strong> {result.total === 1 ? 'person' : 'people'}
                </li>
                <li className="ok">
                    <strong>{result.valid}</strong> ready
                </li>
                <li className={result.invalid ? 'bad' : ''}>
                    <strong>{result.invalid}</strong> with errors
                </li>
            </ul>
            {result.ignored_columns.length > 0 && (
                <p className="muted">Ignored column(s): {result.ignored_columns.join(', ')}</p>
            )}
            {result.invalid > 0 && (
                <p className="muted">
                    Rows with errors will be skipped. Fix them in the file and upload it again.
                </p>
            )}
            <label className="inline-check">
                <input
                    type="checkbox"
                    checked={onlyProblems}
                    onChange={(e) => setOnlyProblems(e.target.checked)}
                />
                Show only rows that need attention
            </label>
            <div className="table-wrap" tabIndex={0} role="region" aria-label="Patients in the file">
                <table className="bulk-table">
                    <thead>
                        <tr>
                            <th scope="col">Line</th>
                            <th scope="col">Name</th>
                            <th scope="col">Phone</th>
                            <th scope="col">Reason</th>
                            <th scope="col">Appointment</th>
                            <th scope="col">Doctor</th>
                            <th scope="col">Clinic</th>
                            <th scope="col">Patient ref.</th>
                            <th scope="col">Status</th>
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((r) => (
                            <tr key={r.line} className={r.valid ? '' : 'invalid'}>
                                <td className="num">{r.line}</td>
                                <td>{r.name || '—'}</td>
                                <td className="mono">{r.phone || '—'}</td>
                                <td>{reasonLabel(r.reason) ?? (r.reason || '—')}</td>
                                <td>
                                    {r.valid && r.appointment_date
                                        ? formatAppointment(r.appointment_date, r.appointment_time)
                                        : [r.appointment_date, r.appointment_time]
                                              .filter(Boolean)
                                              .join(' ') || '—'}
                                </td>
                                <td>{r.doctor || '—'}</td>
                                <td>{r.clinic || '—'}</td>
                                <td>{r.patient_reference || '—'}</td>
                                <td>
                                    {r.valid ? (
                                        <span className="row-ok">Ready</span>
                                    ) : (
                                        <ul className="row-errors">
                                            {r.errors.map((e) => (
                                                <li key={e}>{e}</li>
                                            ))}
                                        </ul>
                                    )}
                                    {r.warnings.map((w) => (
                                        <div key={w} className="row-warning">
                                            {w}
                                        </div>
                                    ))}
                                </td>
                            </tr>
                        ))}
                        {rows.length === 0 && (
                            <tr>
                                <td colSpan={9} className="muted center">
                                    Every row is ready.
                                </td>
                            </tr>
                        )}
                    </tbody>
                </table>
            </div>
        </section>
    )
}

export default function BulkCalling() {
    const { me } = useOutletContext()
    const [error, setError] = useState(null)
    const [dragging, setDragging] = useState(false)
    const dispatch = useAppDispatch()
    const preview = useAppSelector(selectCsvFiles)[0] ?? null // { fileName, uploadedAt, result }
    const [upload, { isLoading }] = usePreviewBulkCsvMutation()

    const handle = async (file) => {
        if (!file) return
        setError(null)
        const problem = checkFile(file)
        if (problem) return setError(problem)
        try {
            const result = await upload({ uid: me.uid, file }).unwrap()
            const uploadedAt = new Date().toISOString()
            rememberCsvFile(uploadedAt, file) // the bytes a bulk call will send
            dispatch(csvUploaded({ fileName: file.name, uploadedAt, result }))
        } catch (err) {
            setError(errorMessage(err, 'Could not read the file.'))
        }
    }
    const clear = () => {
        dispatch(csvCleared())
        forgetCsvFiles()
        setError(null)
    }

    return (
        <div className="page-column">
            <div className="page-top">
                <h1 className="page-title">Bulk Calling</h1>
            </div>
            <div className="page-body bulk-body">
                {!preview && (
                    <>
                        <p className="lead">
                            Upload a CSV file with one person per row. Each row is checked and shown below
                            before anything happens; nothing is called yet.
                        </p>
                        <label
                            className={`file-drop ${dragging ? 'dragging' : ''} ${isLoading ? 'busy' : ''}`}
                            onDragOver={(e) => {
                                e.preventDefault()
                                setDragging(true)
                            }}
                            onDragLeave={() => setDragging(false)}
                            onDrop={(e) => {
                                e.preventDefault()
                                setDragging(false)
                                void handle(e.dataTransfer.files?.[0])
                            }}
                        >
                            <svg viewBox="0 0 24 24" width="32" height="32" aria-hidden>
                                <path
                                    d="M12 16V4m0 0-4 4m4-4 4 4M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"
                                    fill="none"
                                    stroke="currentColor"
                                    strokeWidth="1.6"
                                    strokeLinecap="round"
                                    strokeLinejoin="round"
                                />
                            </svg>
                            <span className="file-drop-title">
                                {isLoading ? 'Checking the file…' : 'Choose a CSV file or drop it here'}
                            </span>
                            <span className="muted">.csv, up to 1 MB and 1,000 rows</span>
                            <input
                                type="file"
                                accept=".csv,text/csv"
                                aria-label="CSV file of people to call"
                                disabled={isLoading}
                                onChange={(e) => {
                                    const f = e.target.files?.[0]
                                    e.target.value = ''
                                    void handle(f)
                                }}
                            />
                        </label>
                        {error && (
                            <div className="banner error" role="alert">
                                {error}
                            </div>
                        )}
                        <section className="bulk-format" aria-labelledby="bulk-format-title">
                            <div className="bulk-format-head">
                                <h2 id="bulk-format-title">File format</h2>
                                <button type="button" onClick={downloadSample}>
                                    Download sample CSV
                                </button>
                            </div>
                            <p className="muted">
                                The first row names the columns. Common spellings are recognised too (for
                                example “Mobile Number”, “Appointment Date”, “Hospital”, “UHID”).
                            </p>
                            <table className="bulk-table format-table">
                                <thead>
                                    <tr>
                                        <th scope="col">Column</th>
                                        <th scope="col">What it holds</th>
                                        <th scope="col" />
                                    </tr>
                                </thead>
                                <tbody>
                                    {COLUMNS.map((c) => (
                                        <tr key={c.name}>
                                            <td className="mono">{c.name}</td>
                                            <td>{c.note}</td>
                                            <td className="muted">{c.required ? 'Required' : 'Optional'}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </section>
                    </>
                )}
                {preview && (
                    <PreviewTable result={preview.result} fileName={preview.fileName} onClear={clear} />
                )}
            </div>
        </div>
    )
}
