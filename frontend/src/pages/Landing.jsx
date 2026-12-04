import { lazy, Suspense } from 'react'
import '@fontsource-variable/geist/wght.css'
import '@fontsource-variable/geist-mono/wght.css'
import Chapters from '../features/landing/Chapters.jsx'
import Defer from '../features/landing/Defer.jsx'
import Link from '../features/landing/Link.jsx'
import Logo from '../features/landing/Logo.jsx'
import Nav from '../features/landing/Nav.jsx'
import Hero from '../features/landing/sections/Hero.jsx'
import { useVoiceStage } from '../features/landing/stage/useVoiceStage.js'
import '../styles/tokens.css'
import '../features/landing/landing.css'

const VoiceStage = lazy(() => import('../features/landing/stage/VoiceStage.jsx'))
const Explain = lazy(() => import('../features/landing/sections/Explain.jsx'))
const Demo = lazy(() => import('../features/landing/sections/Demo.jsx'))
const UseCases = lazy(() => import('../features/landing/sections/UseCases.jsx'))
const HowItWorks = lazy(() => import('../features/landing/sections/HowItWorks.jsx'))
const ConfigPreview = lazy(() => import('../features/landing/sections/ConfigPreview.jsx'))
const Architecture = lazy(() => import('../features/landing/sections/Architecture.jsx'))
const RealtimeMatters = lazy(() => import('../features/landing/sections/RealtimeMatters.jsx'))
const CallToAction = lazy(() => import('../features/landing/sections/CallToAction.jsx'))

// The public site. It renders at once (text, CSS orb, buttons); the 3D scene and every section
// below the hero are fetched afterwards, so the first paint never waits for them.
export default function Landing() {
    const voiceStage = useVoiceStage()

    return (
        <div className="lp" data-stage={voiceStage.status}>
            <Nav />
            <Chapters />

            {voiceStage.enabled && (
                <VoiceStageBoundary
                    tier={voiceStage.tier}
                    onReady={voiceStage.onReady}
                    onGiveUp={voiceStage.onGiveUp}
                />
            )}

            <main>
                <Hero />
                <Defer id="what" chapter="What it is" minHeight="430vh">
                    <Explain />
                </Defer>
                <Defer id="demo" chapter="Live demo" minHeight="820px">
                    <Demo />
                </Defer>
                <Defer id="use-cases" chapter="What it can do" minHeight="330vh">
                    <UseCases />
                </Defer>
                <Defer id="how" chapter="How it works" minHeight="640vh">
                    <HowItWorks />
                </Defer>
                <Defer id="build" chapter="Build an agent" minHeight="860px">
                    <ConfigPreview />
                </Defer>
                <Defer id="architecture" chapter="The real-time loop" minHeight="900px">
                    <Architecture />
                </Defer>
                <Defer id="realtime" chapter="Why real-time" minHeight="1000px">
                    <RealtimeMatters />
                </Defer>
                <Defer id="get-started" chapter="Get started" minHeight="100vh">
                    <CallToAction />
                </Defer>
            </main>

            <footer className="lp-footer">
                <div className="lp-wrap">
                    <Link to="/" className="lp-brand">
                        <Logo />
                        <span>
                            <b>Real-Time</b> Voice Agent
                        </span>
                    </Link>
                    <nav aria-label="Footer">
                        <Link to="/checkin" transition>
                            Sign in
                        </Link>
                        <Link to="/checkin?mode=register" transition>
                            Sign up
                        </Link>
                    </nav>
                </div>
            </footer>
        </div>
    )
}

function VoiceStageBoundary(props) {
    return (
        <Suspense fallback={null}>
            <VoiceStage {...props} />
        </Suspense>
    )
}
