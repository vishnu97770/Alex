import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { errorMessage } from '../../api/api'
import { useAppSelector } from '../../app/hooks'
import { useCall } from '../../features/call/CallProvider'
import { LIVE } from '../../features/call/slice'
const LABEL = {
    idle: 'Not connected',
    connecting: 'Connecting…',
    waiting_for_agent: 'Waiting for the agent…',
    connected: 'Connected',
    reconnecting: 'Reconnecting…',
    ended: 'Call ended',
    failed: 'Call failed',
}
// A phone call once the agent is in the room: where the patient's phone is.
const PHONE_LABEL = {
    dialing: 'Calling the patient…',
    ringing: 'Ringing…',
    active: 'On the phone',
    hangup: 'The patient hung up',
}

// An agent that has been idle is started again for the next call (LiveKit Cloud's free plan stops it when idle), so
// the first call after a quiet spell can wait 20-30 s. After this long, say so instead of leaving a bare "Waiting".
export const WAKE_HINT_AFTER_MS = 5000
export const WAKE_HINT = 'The agent is waking up. The first call after a quiet spell can take up to 30 seconds.'

function useSlowAgent(status) {
    const [slow, setSlow] = useState(false)
    useEffect(() => {
        setSlow(false)
        if (status !== 'waiting_for_agent') return undefined
        const timer = setTimeout(() => setSlow(true), WAKE_HINT_AFTER_MS)
        return () => clearTimeout(timer)
    }, [status])
    return slow && status === 'waiting_for_agent'
}
export default function CallControls({ backTo }) {
    const { status, muted, error, mode, phoneStatus } = useAppSelector((s) => s.call)
    const phone = mode === 'phone'
    const { client, start, end, setMuted } = useCall()
    const [restartError, setRestartError] = useState(null)
    const [restarting, setRestarting] = useState(false)
    const live = LIVE.includes(status)
    const slowAgent = useSlowAgent(status)
    const callAgain = async () => {
        setRestartError(null)
        setRestarting(true)
        try {
            await start(client)
        } catch (err) {
            setRestartError(errorMessage(err, 'Could not start the call. Please try again.'))
        } finally {
            setRestarting(false)
        }
    }
    const shownError = restartError ?? error
    return (
        <div className="controls">
            {shownError && (
                <div className="banner error" role="alert">
                    {shownError}
                </div>
            )}
            <div className="row">
                <span className={`dot ${status}`} aria-hidden />{' '}
                <span aria-live="polite">
                    {phone && status === 'connected'
                        ? (PHONE_LABEL[phoneStatus] ?? PHONE_LABEL.dialing)
                        : LABEL[status]}
                </span>
            </div>
            {slowAgent && <p className="muted wake-hint">{WAKE_HINT}</p>}
            <div className="row">
                {!live && (
                    <>
                        <Link className="button" to={backTo}>
                            Back to Your Agent
                        </Link>
                        {client && (
                            <button
                                className="primary"
                                onClick={() => void callAgain()}
                                disabled={restarting}
                            >
                                {restarting ? 'Starting…' : 'Call again'}
                            </button>
                        )}
                    </>
                )}
                {live && (
                    <>
                        {!phone && (
                            <button onClick={() => void setMuted(!muted)} aria-pressed={muted}>
                                {muted ? 'Unmute' : 'Mute'}
                            </button>
                        )}
                        <button className="danger" onClick={() => void end()}>
                            End call
                        </button>
                    </>
                )}
            </div>
        </div>
    )
}
