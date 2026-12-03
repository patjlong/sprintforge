<!--
  StudentView.vue: the student exam page (#/student, the default view). SprintForgeShell.vue mounts it, and the
  Setup tab's Open student view opens it in a new tab.
  Flow: the intro card (setup from api.setup, a name, consent), then Begin connects the avatar link
  (useAvatarLink.js) and calls api.start. The examiner speaks; the student answers by holding the button or the
  space bar (MediaRecorder, sent with api.answerAudio) or by typing (api.answerText). In a hands-free exam
  (answer_style "hands_free", voiceTurn.js) there is no button: the microphone opens when the student's turn starts,
  the answer is sent after a 2-second pause (or I'm done), and a redo is asked for out loud. Repeat and End exam use
  api.repeat and api.end (End exam asks first), and the last line leads to Exam complete.
  Live: api.js calls /gw/interview/* on the gateway (127.0.0.1:38100), and the avatar link calls /offer,
  /is_speaking (every 300 ms while the examiner speaks) and /interrupt_talk on the lip sync backend (38110).
  Demo: demoApi.js runs a scripted exam in the browser and demoLink.js plays pre-generated clips. Spoken answers
  are recorded in the page but not transcribed, and a lip sync avatar shows its still image with voice bars.
  Avatars by render type: lipsync streams video into the video element; pixel, puppet and sprite draw in
  PixelAvatar.vue, PuppetAvatar.vue and SpriteAvatar.vue with the voice in the audio element; any other type
  shows its still image. examActive in mode.js is true from Begin until done, so the Live switch asks first.
  2026-10-13: a synthetic persona (synthetic true or a disclosure string on the avatar, box contract section 8,
  such as Professor Duke) carries the caption "AI-generated persona, not a real person" on the intro card and
  under the stage.
-->
<template>
  <div class="student">
    <!-- the professor's "Open student view": a demo that saves nothing (studentGuards.js) -->
    <div v-if="professorDemo" class="demo-banner" role="status">
      <strong>{{ DEMO_BANNER }}</strong>
      <span>{{ DEMO_NOTE }}</span>
      <button type="button" class="sf-btn small" @click="exitDemo">Exit demo</button>
    </div>
    <!-- Before the exam: what happens, consent, and the one click that also lets the browser play audio -->
    <!-- the setup is still on its way: say so, instead of flashing a card of default values -->
    <section v-if="phase === 'intro' && loadingSetup" class="intro sf-card" role="status">
      <p class="lede">Loading your exam.</p>
    </section>
    <!-- first: which course and exam (only when there is more than one to choose from) -->
    <section v-else-if="phase === 'intro' && choosingExam" class="intro sf-card choose-exam" aria-labelledby="choose-title">
      <p class="sf-eyebrow">Student</p>
      <h1 id="choose-title">Choose your exam</h1>
      <p class="lede">Pick your course, then the exam you are here to take. Your name and JAC card number come next.</p>
      <label class="sf-field">
        <span>Course</span>
        <select v-model="pickedCourse" class="sf-select" @change="pickCourse">
          <option v-for="c in pickableCourses" :key="c.id" :value="c.id">{{ c.code ? c.code + ' · ' : '' }}{{ c.title }}</option>
        </select>
      </label>
      <fieldset class="exam-options">
        <legend>Exam</legend>
        <label v-for="e in courseExams" :key="e.exam_id" class="exam-option" :class="{ picked: pickedExam === e.exam_id }">
          <input v-model="pickedExam" type="radio" name="sf-exam" :value="e.exam_id" />
          <span><strong>{{ e.exam_title }}</strong><small>{{ examWords(e) }}</small></span>
        </label>
      </fieldset>
      <div class="intro-actions">
        <button class="sf-btn primary big" :disabled="!pickedExam" @click="confirmExam">Continue</button>
      </div>
    </section>
    <section v-else-if="phase === 'intro'" class="intro sf-card">
      <p v-if="examChoices.length > 1 && !confirming" class="change-exam"><button class="link-btn" :disabled="busy" @click="changeExam">Choose a different exam</button></p>
      <div class="intro-top">
        <img v-if="setup.avatar" class="intro-avatar" :src="setup.avatar.image_url" :alt="setup.avatar.name" />
        <div>
          <p class="sf-eyebrow">{{ setup.modeLabel }}{{ setup.course ? ' · ' + setup.course : '' }}</p>
          <h1>{{ setup.title || 'Practice exam' }}</h1>
          <p v-if="disclosure" class="disclosure">{{ disclosure }}</p>
        </div>
      </div>
      <!-- the exam could not be loaded: said at the top, where it is seen first, with the way to retry -->
      <div v-if="setupFailed" ref="setupAlert" class="setup-failed" role="alert">
        <p>This exam could not be loaded. Check that you are on the class network, then press Try again.</p>
        <p v-if="setupError" class="fine-left">{{ setupError }}</p>
        <button class="sf-btn small" @click="loadSetup">Try again</button>
      </div>
      <fieldset class="intro-form" :disabled="setupFailed">
      <template v-if="!confirming">
      <h2 class="sf-section-title">1. About your exam</h2>
      <p v-if="setup.questions === 0" class="lede">This exam has no questions yet. Ask your professor.</p>
      <p v-else-if="setup.mode === 'index_cards'" class="lede">
        {{ setup.boardSize }} index cards are face down on the table. Turn over any card you like and answer its question out loud,
        then one follow-up on it. You answer {{ setup.questions }} card{{ setup.questions === 1 ? '' : 's' }} in all.
      </p>
      <p v-else class="lede">
        {{ setup.avatar ? setup.avatar.name : 'The examiner' }} will ask you {{ setup.questions }} question{{ setup.questions === 1 ? '' : 's' }},
        one at a time, and sometimes a short follow-up. Answer out loud.
      </p>
      <p v-if="setup.modeNote" class="mode-note">{{ setup.modeNote }}</p>
      <p v-if="demoMode" class="mode-note">Demo mode: the examiner follows a script, and spoken answers are not turned into text.</p>
      <ul class="facts">
        <li>{{ micNotice }}</li>
        <li v-if="demoMode">This scripted demo keeps test text in this browser. Speech is not transcribed, and no answer audio or student video is saved.</li>
        <li v-else>{{ BOX ? 'Your speech is transcribed on the class SprintForge server, which is not connected to the internet.' : 'Your speech is transcribed on this computer.' }} Submitted answer recordings and transcripts are saved; no student video is recorded.</li>
        <li>Your professor can review your transcripts and play your answer recordings. Your professor makes the final grading decision.</li>
      </ul>
      <!-- Index cards: display choices the student makes for themselves; nothing to explain, nothing saved -->
      <fieldset v-if="setup.mode === 'index_cards'" class="display-options">
        <legend>Card display (optional)</legend>
        <label><input v-model="cardContrast" type="checkbox" /> High contrast cards</label>
        <label><input v-model="cardLarge" type="checkbox" /> Larger card text</label>
        <p class="fine-left">For this exam on this screen only. It is not saved, and your professor does not see it.</p>
      </fieldset>
      <h2 class="sf-section-title">2. Your details</h2>
      <div class="student-fields">
        <label class="sf-field"><span>Student first name</span><input v-model="firstName" class="sf-input" maxlength="60" autocomplete="given-name" required /></label>
        <label class="sf-field"><span>Student last name</span><input v-model="lastName" class="sf-input" maxlength="60" autocomplete="family-name" required /></label>
        <label class="sf-field"><span>JAC card number (9 digits)</span><input :value="jacNumber" class="sf-input" type="text" inputmode="numeric" pattern="[0-9]{9}" autocomplete="off" required aria-describedby="jac-help" @input="onJacInput" /></label>
      </div>
      <p id="jac-help" class="fine-left">Enter all nine digits, including any leading zeros. Use an invented number for prototype testing.</p>
      <p class="fine-left">These details are self-reported; university sign-in is not available in this prototype.</p>
      <p v-if="setup.sessionMinutes" class="fine-left time-note">You have <strong>{{ setup.sessionMinutes }} minutes</strong> for this exam, counted from when you first start. If you are disconnected, come back with the same details to continue where you left off.</p>
      <p v-if="setup.identityCheck === 'class_list'" class="fine-left">Your name and JAC card number are checked against your course's class list. Use the name your professor has on file.</p>
      <p v-if="setup.timeLimit" class="fine-left">
        You also have <strong>{{ answerLimitText }}</strong> to answer each question. That clock runs only during your turn, not
        while the examiner is speaking. When it runs out, whatever you have said or typed so far is sent and the exam moves on.
      </p>
      <p v-if="setup.redosAllowed && handsFree" class="fine-left">
        Want another try at an answer? Just say <strong>"Can I redo that one?"</strong> right after you answer, even if the examiner has
        already moved on ({{ setup.redosAllowed === 1 ? 'once' : setup.redosAllowed + ' times' }} per question). Your earlier answer stays in
        your professor's record, marked as redone.
      </p>
      <p v-else-if="setup.redosAllowed" class="fine-left">
        After you record an answer you can listen to it{{ setup.showTranscript ? ' and read what was heard' : '' }}, then submit it or record it again
        ({{ setup.redosAllowed === 1 ? 'once' : setup.redosAllowed + ' times' }} per question). You have 30 seconds to decide; after that the
        answer is submitted as it is. A redone recording is deleted, never saved.
      </p>
      <h2 class="sf-section-title">3. Recording information and consent</h2>
      <div class="privacy-actions">
        <button class="sf-btn" :disabled="!privacy" :aria-expanded="documentOpen" aria-controls="privacy-document" @click="documentOpen = !documentOpen">
          {{ documentOpen ? 'Close privacy information' : 'Read recording and privacy information' }}
        </button>
        <button class="sf-btn small" :disabled="!privacy" @click="downloadPrivacy">Download a copy</button>
      </div>
      <section v-if="documentOpen && privacy" id="privacy-document" class="privacy-document" aria-labelledby="privacy-title">
        <h2 id="privacy-title">{{ privacy.title }}</h2>
        <p class="fine-left">Version: {{ privacy.version }}</p>
        <div class="privacy-text">{{ privacy.text }}</div>
      </section>
      <p v-if="privacy && !documentOpen && !consent" class="fine-left unlock-hint">Open the information above to unlock this box.</p>
      <label class="consent">
        <input v-model="consent" type="checkbox" :disabled="!privacy || !documentOpen" />
        <span>I have reviewed the information and agree to my test answer recordings and transcripts being saved for professor review.</span>
      </label>
      <label class="sf-field"><span>Type your full name to sign this test consent</span><input v-model="typedSignature" class="sf-input" maxlength="120" autocomplete="off" /></label>
      <label class="consent"><input v-model="ageAttested" type="checkbox" /><span>I am 18 or older.</span></label>
      <p class="fine">This prototype stores a local test acknowledgement. JMU sign-in, staff countersignature and emailed consent copies are not connected.</p>
      <p class="fine">Development draft for invented test answers. Open the information before agreeing. Scrolling is not required. Submitted spoken answers are retained for professor playback.</p>
      <p class="alt-line"><button class="link-btn" @click="chooseAlternative">{{ privacy?.ui?.alternative_button || 'Use alternative format' }}</button></p>
      </template>
      <section v-else class="confirm-start" aria-labelledby="confirm-title">
        <h2 id="confirm-title" ref="confirmHeading" tabindex="-1">4. Confirm and {{ resumeInfo ? 'continue' : 'start' }}</h2>
        <p v-if="resumeInfo" class="resume-note">
          You already started this exam and it is not finished (question {{ resumeInfo.question_number }} of {{ resumeInfo.question_total }}<template v-if="resumeInfo.seconds_left != null">, {{ Math.ceil(resumeInfo.seconds_left / 60) }} minute{{ Math.ceil(resumeInfo.seconds_left / 60) === 1 ? '' : 's' }} left</template>).
          Continuing picks up where you left off. The time keeps counting from your first start.
        </p>
        <p>{{ micNotice }} Your submitted spoken answers will be saved as audio and text for professor review.</p>
        <p><strong>{{ firstName }} {{ lastName }}</strong> · JAC card number: *****{{ jacNumber.slice(-4) }}</p>
        <p>Confirm that you want to start this exam and allow that microphone capture.</p>
        <label class="consent"><input v-model="sessionConsent" type="checkbox" /><span>I confirm my consent for this exam session.</span></label>
        <p class="alt-line"><button class="link-btn" @click="chooseAlternative">{{ privacy?.ui?.alternative_button || 'Use alternative format' }}</button></p>
      </section>
      <div class="intro-actions">
        <button v-if="confirming" class="sf-btn" :disabled="busy" @click="confirming = false">Back</button>
        <button v-if="!confirming" class="sf-btn primary big" :disabled="missing.length > 0 || busy" @click="continueToConfirmation">
          {{ busy ? 'Checking' : 'Continue' }}
        </button>
        <button v-else class="sf-btn primary big" :disabled="!consent || !sessionConsent || busy" @click="begin">
          {{ busy ? 'Starting' : resumeInfo ? 'Continue my exam' : 'Start exam and record my answers' }}
        </button>
      </div>
      <!-- why Continue is greyed: the next things to do, right under the button -->
      <div v-if="!confirming && missing.length" class="missing" role="status">
        <p>Before you can continue:</p>
        <ul><li v-for="step in missing.slice(0, 3)" :key="step">{{ step }}</li></ul>
      </div>
      </fieldset>
      <p v-if="setup.sample" class="sample-note">This bank is a sample with invented questions.</p>
      <p v-if="alternative" ref="alternativeNote" class="mode-note" role="status">
        You chose the alternative format. {{ privacy?.ui?.alternative_note || 'No exam was started. Close this page and ask your professor to arrange the alternative format.' }}
        <button class="link-btn" @click="alternative = false">Go back to the exam</button>
      </p>
      <p v-if="error" ref="introError" class="error" role="alert">{{ error }}</p>
    </section>

    <!-- The exam -->
    <section v-else class="live" :class="{ call: handsFree }">
      <!-- focus lands here when the exam starts, so it does not drop to the page body -->
      <h2 ref="liveHeading" class="sf-sr" tabindex="-1">Exam in progress with {{ persona }}</h2>
      <p v-if="phase !== 'done'" class="recording-banner" role="note">{{ examBanner }}</p>
      <div class="stage" :class="{ cards: board }">
        <div class="frame" :class="[frameClass, isStatic ? 'static' : '']">
          <!-- A wide 16:9 stage in layers: the exam background, the avatar, (later) the professor's live camera -->
          <ExamStage :background="setup.background" :soft="setup.backgroundSoft" :cutout="avatarCutout">
          <!-- Lip-sync avatars stream video; animated-image avatars show their picture and play the voice only -->
          <!-- The live picture is never still: it sways and breathes all the time, leans in while the student answers
               and tilts while the next line is prepared (presentation only; the rules are at .live-video below) -->
          <div v-if="!isStatic" class="live-video" :class="`is-${spriteState}`">
            <div class="live-pose">
              <video ref="videoEl" autoplay playsinline @loadeddata="videoReady = true"></video>
            </div>
          </div>
          <template v-else>
            <!-- 2D sprite avatars draw their own blinks, poses and voice-driven mouth -->
            <!-- pixel avatars play the move the local model picked for each line, then talk, listen or think -->
            <PixelAvatar
              v-if="isPixel"
              :avatar-id="setup.avatar.id"
              :state="spriteState"
              :move="avatarMove"
              :fallback-src="setup.avatar.image_url"
              :label="setup.avatar.name"
            />
            <!-- talking cut-out avatars (Duke Dog): the jaw drops with the voice level, with blinks and head motion -->
            <PuppetAvatar
              v-else-if="isPuppet"
              :rig="puppetRig"
              :cutout="avatarCutout"
              :state="spriteState"
              :media="videoEl"
              :fallback-src="setup.avatar.image_url"
              :label="setup.avatar.name"
            />
            <SpriteAvatar
              v-else-if="isSprite"
              :avatar-id="setup.avatar.id"
              :state="spriteState"
              :media="videoEl"
              :fallback-src="setup.avatar.image_url"
              :label="setup.avatar.name"
            />
            <img v-else class="still" :src="setup.avatar.image_url" :alt="setup.avatar.name" />
            <audio ref="videoEl" autoplay @playing="videoReady = true"></audio>
          </template>
          <template #overlay>
            <div v-if="isStatic && !isSprite && !isPixel && !isPuppet" class="voice-bars" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>
            <div v-if="!videoReady && !isStatic" class="frame-wait">Connecting to the examiner</div>
            <!-- index cards: the table and the turned-over card show their own labels, so this one steps aside -->
            <div v-show="!(board && (board.choosing || revealing != null || currentCard))" class="frame-state">{{ frameLabel }}</div>
            <!-- Index cards: the turned-over card takes over the stage while the student answers it and its follow-up -->
            <IndexCardFull
              v-if="currentCard && revealing == null && phase !== 'done'"
              :card="currentCard"
              :position="progress.n"
              :target="progress.total"
              :status="frameLabel"
              :high-contrast="cardContrast"
              :large="cardLarge"
            />
            <!-- Index cards: the table of face-down cards, over the examiner while the student picks one -->
            <IndexCardBoard
              v-if="board && (board.choosing || revealing != null) && phase !== 'done'"
              :cards="board.cards"
              :choosing="choosingCard"
              :answered="board.answered"
              :target="board.target"
              :revealing="revealing"
              :high-contrast="cardContrast"
              @flip="flipCard"
            />
          </template>
          </ExamStage>
        </div>
        <p v-if="disclosure" class="disclosure stage-disclosure">{{ disclosure }}</p>
        <p v-if="demoStill" class="demo-still-note">Lip sync runs in Live mode.</p>
        <div class="caption" aria-live="polite">
          <p class="caption-who">{{ persona }}</p>
          <p class="caption-text">{{ caption || ' ' }}</p>
        </div>

        <!-- Hands-free exams look like a video call: no sidebar, one slim control bar under the examiner -->
        <template v-if="handsFree">
          <p v-if="heardVisible" class="call-heard"><span>You</span>{{ heard }}</p>
          <div class="call-bar sf-card" role="group" aria-label="Exam controls">
            <template v-if="phase !== 'done'">
              <div class="call-mic" :class="{ talking: phase === 'recording', open: micOn && phase === 'listening' }" :style="{ '--level': levelScale }">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-2.08A7 7 0 0 0 19 12h-2Z" /></svg>
                <span>{{ handsFreeLabel }}</span>
                <span v-if="waiting" class="wait-dots" aria-hidden="true"><i></i><i></i><i></i></span>
              </div>
              <span v-if="progress.total" class="call-meta">Question {{ progress.n }} of {{ progress.total }}</span>
              <span v-if="setup.timeLimit" class="call-meta" :class="{ low: answerClockRunning && answerSecondsLeft <= 15 }" role="timer">
                {{ answerClockRunning ? 'Answer' : 'Answer clock paused' }} {{ answerClockText }}
              </span>
              <span v-if="timeLeftLabel" class="call-meta" :class="{ low: secondsLeft !== null && secondsLeft <= 60 }" role="timer">Exam {{ timeLeftLabel }} left</span>
              <span class="call-spacer"></span>
              <button class="sf-btn primary small" :disabled="!canFinishHandsFree" @click="finishHandsFree()">I'm done</button>
              <button class="sf-btn small" :aria-expanded="typing" @click="typing = !typing">Type instead</button>
              <button v-if="!confirmingEnd" class="sf-btn small danger" :disabled="!sessionId || busy" @click="askEnd">End exam</button>
              <span v-else class="end-confirm" role="group" aria-live="polite">
                <span>End the exam now? You cannot come back to it.</span>
                <button ref="keepGoing" class="sf-btn small" @click="confirmingEnd = false">Keep going</button>
                <button class="sf-btn small danger" :disabled="busy" @click="confirmEnd">Yes, end the exam</button>
              </span>
            </template>
            <template v-else>
              <span class="call-meta"><strong>Exam complete.</strong> {{ endedLine(endedReason) }} You can close this page.</span>
              <span class="call-spacer"></span>
              <button class="link-btn" @click="restart">Start over for the next student</button>
            </template>
          </div>
          <div v-if="typing && phase !== 'done'" class="call-typed">
            <textarea v-model="typed" class="sf-textarea" rows="2" placeholder="Type your answer" aria-label="Type your answer" @keydown.stop></textarea>
            <button class="sf-btn small" :disabled="!canAnswer || !typed.trim()" @click="sendTyped">Send answer</button>
          </div>
          <p v-if="typing && sendHint" class="hint send-hint">{{ sendHint }}</p>
          <p class="sf-sr" aria-live="assertive">{{ statusText }}</p>
          <p class="sf-sr" aria-live="polite">{{ answerAnnounce }}</p>
          <p v-if="answerTimeUpNote" class="call-note" role="status">{{ answerTimeUpNote }}</p>
          <button v-if="micFailed && phase === 'listening'" class="sf-btn small" @click="retryMicrophone">Try the microphone again</button>
          <p v-if="phase === 'paused' && !error" class="call-note" role="alert">{{ pausedNote }}</p>
          <button v-if="phase === 'paused'" class="sf-btn primary" :disabled="busy" @click="recoverMedia">{{ reconnectLabel }}</button>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
        </template>
      </div>

      <aside v-if="!handsFree" class="panel sf-card">
        <div class="progress" v-if="progress.total && phase !== 'done'">
          <div class="progress-row">
            <span>{{ board ? 'Card' : 'Question' }} {{ progress.n }} of {{ progress.total }}</span>
            <span v-if="timeLeftLabel" class="time-left" :class="{ low: secondsLeft !== null && secondsLeft <= 60 }" role="timer" :aria-label="`Time left ${timeLeftLabel}`">{{ timeLeftLabel }} left</span>
            <span v-else class="sf-muted">{{ setup.modeLabel }}</span>
          </div>
          <div class="bar"><i :style="{ width: progressPct + '%' }"></i></div>
        </div>

        <!-- the per-answer clock; the exam's own time left stays in the progress row above -->
        <div v-if="setup.timeLimit && phase !== 'done'" class="answer-timer" :class="{ low: answerClockRunning && answerSecondsLeft <= 15, paused: !answerClockRunning }" role="timer">
          <div class="progress-row">
            <span>{{ answerClockRunning ? 'Time left for this answer' : 'Answer clock paused' }}</span>
            <span class="answer-timer-num">{{ answerClockText }}</span>
          </div>
          <div class="bar"><i :style="{ width: answerPct + '%' }"></i></div>
        </div>
        <p class="sf-sr" aria-live="polite">{{ answerAnnounce }}</p>

        <p v-if="phase !== 'done'" class="status" :class="phase" aria-live="assertive">{{ statusText }}<span v-if="waiting" class="wait-dots" aria-hidden="true"><i></i><i></i><i></i></span></p>
        <p v-if="answerTimeUpNote" class="answer-time-up" role="status">{{ answerTimeUpNote }}</p>

        <template v-if="phase !== 'done'">
          <section v-if="phase === 'reviewing' && draft" class="review" aria-labelledby="review-title">
            <h3 id="review-title" class="heard-label">Check your answer before you submit it</h3>
            <div v-if="!draftRetry" class="review-timer" :class="{ low: reviewSecondsLeft <= 10 }" role="timer">
              <div class="progress-row">
                <span>Time to review</span>
                <span class="answer-timer-num">0:{{ String(reviewSecondsLeft).padStart(2, '0') }}</span>
              </div>
              <div class="bar"><i :style="{ width: reviewPct + '%' }"></i></div>
            </div>
            <!-- what was heard, in text: the server sends it only when the exam's setting shows the transcript -->
            <div v-if="draft.transcript" class="review-heard">
              <p class="heard-label">What we heard you say</p>
              <p class="heard-text">{{ draft.transcript }}</p>
            </div>
            <audio class="review-audio" :src="draft.url" controls preload="auto"></audio>
            <div class="review-actions">
              <button class="sf-btn primary" :disabled="busy" @click="submitDraft()">Submit answer</button>
              <button class="sf-btn" :disabled="busy || draft.redosLeft < 1" @click="redoAnswer">
                {{ draft.redosLeft < 1 ? 'No redos left' : `Redo (${draft.redosLeft} left)` }}
              </button>
            </div>
            <p v-if="draftRetry" class="fine-left review-note">Your recording is kept. Retry Submit to confirm it was saved. Redo is available while the server's review time allows it.</p>
            <p v-else class="fine-left review-note">When the review time ends, this answer is submitted as it is. Redo deletes this recording and gives you the full answer time again.</p>
          </section>
          <template v-else>
          <button
            class="talk"
            :class="{ recording: phase === 'recording', ready: canAnswer }"
            :disabled="!canAnswer && phase !== 'recording'"
            :aria-label="phase === 'recording' ? 'Release to send your answer' : 'Hold to answer'"
            :aria-pressed="phase === 'recording'"
            @pointerdown.prevent="onTalkDown"
            @pointerup.prevent="stopRecording"
            @pointercancel="stopRecording"
            @keydown.space.prevent="onTalkKeyDown"
            @keydown.enter.prevent="onTalkKeyDown"
            @keyup.space.prevent="stopRecording"
            @keyup.enter.prevent="stopRecording"
            @contextmenu.prevent
          >
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-2.08A7 7 0 0 0 19 12h-2Z" /></svg>
            <span>{{ phase === 'recording' ? 'Release to send' : 'Hold to answer' }}</span>
          </button>
          <p class="hint">Or hold the space bar while you talk.</p>
          <p v-if="setup.redosAllowed > 0 && redosLeft < 1 && canAnswer" class="hint no-redo-note">
            No redos left for this question. Your answer is submitted when you release.
          </p>
          </template>

          <div v-if="heardVisible" class="heard">
            <p class="heard-label">{{ lastInput === 'typed' ? 'You typed' : 'We heard' }}</p>
            <p class="heard-text">{{ heard }}</p>
            <p v-if="demoNote" class="heard-note">{{ demoNote }}</p>
          </div>

          <details v-if="board" class="typed display-live">
            <summary>Card display</summary>
            <fieldset class="display-options">
            <label><input v-model="cardContrast" type="checkbox" /> High contrast cards</label>
            <label><input v-model="cardLarge" type="checkbox" /> Larger card text</label>
            <p class="fine-left">For this exam on this screen only. It is not saved, and your professor does not see it.</p>
            </fieldset>
          </details>

          <details ref="typedDetails" class="typed">
            <summary>Type your answer instead</summary>
            <textarea v-model="typed" class="sf-textarea" rows="3" placeholder="Type your answer" aria-label="Type your answer" @keydown.stop></textarea>
            <button class="sf-btn small" :disabled="!canAnswer || !typed.trim()" @click="sendTyped">Send answer</button>
            <p v-if="sendHint" class="hint send-hint">{{ sendHint }}</p>
          </details>

          <div class="actions">
            <button class="sf-btn small" :disabled="!sessionId || busy || phase !== 'listening'" @click="repeat">Repeat the question</button>
            <button v-if="!confirmingEnd" class="sf-btn small danger" :disabled="!sessionId || busy" @click="askEnd">End exam</button>
            <div v-else class="end-confirm" role="group" aria-live="polite">
              <span>End the exam now? You cannot come back to it.</span>
              <button ref="keepGoing" class="sf-btn small" @click="confirmingEnd = false">Keep going</button>
              <button class="sf-btn small danger" :disabled="busy" @click="confirmEnd">Yes, end the exam</button>
            </div>
          </div>
        </template>

        <div v-else class="done">
          <h2>Exam complete</h2>
          <p>{{ endedLine(endedReason) }}</p>
          <p>You can close this page.</p>
          <button class="link-btn" @click="restart">Start over for the next student</button>
        </div>
        <p v-if="phase === 'paused' && !error" role="alert">{{ pausedNote }}</p>
        <p v-if="phase === 'paused' && draft" role="status">Your reviewed recording is kept in this window. Reconnect to Submit or Redo.</p>
        <button v-if="phase === 'paused'" class="sf-btn primary" :disabled="busy" @click="recoverMedia">{{ reconnectLabel }}</button>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
      </aside>
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { api, modeLabel, sleep } from './api.js'
import { useAvatarLink } from './useAvatarLink.js'
import { examActive, isDemo } from './mode.js'
import { createDirectSpeech } from './directSpeech.js'
import SpriteAvatar from './SpriteAvatar.vue'
import PixelAvatar from './PixelAvatar.vue'
import PuppetAvatar from './PuppetAvatar.vue'
import ExamStage from './ExamStage.vue'
import IndexCardBoard from './IndexCardBoard.vue'
import IndexCardFull from './IndexCardFull.vue'
import { createMicrophone } from './microphone.js'
import { createVoiceTurn } from './voiceTurn.js'
import { DEMO_BANNER, DEMO_NOTE, exitDemoUrl, isProfessorDemo, endedLine, examCourses, examRows, examsOf, examWords, missingSteps, needsExamChoice, sendHintText, spaceKeyAction, startingChoice, waitingText } from './studentGuards.js'

// ---- state: the avatar link, the session phase and the setup shown on the intro card ----
const link = useAvatarLink()
let audioToken = null
let audioTurn = null
const directSpeech = createDirectSpeech(() => api.examinerAudio(sessionId.value, audioToken, audioTurn))
const directAudio = ref(false)
const phase = ref('intro') // intro | connecting | speaking | listening | recording | transcribing | done
const setup = ref({ title: '', modeLabel: 'Oral exam', modeNote: '', course: '', questions: 5, sample: false, avatar: null, timeLimit: null, background: null, backgroundSoft: false })
// demo mode has no avatar backend: a lip-sync avatar shows its still with the voice bars instead
const demoMode = isDemo()
// the professor's student view: saves nothing on the server (POST /interview/demo_start), Exit demo goes back to Setup
const professorDemo = isProfessorDemo(typeof window !== 'undefined' ? window.location : null)
async function exitDemo() {
  try { if (sessionId.value) await api.end(sessionId.value) } catch { /* kept in memory only; nothing to clean up */ }
  window.location.assign(exitDemoUrl(window.location))
}
// Box build (VITE_SF_BOX=1, replaced at build time): the page is served by the class server, not a laptop
const BOX = import.meta.env.VITE_SF_BOX === '1'
const isStatic = computed(() => demoMode || directAudio.value || !setup.value.avatar || setup.value.avatar.render !== 'lipsync')
const demoStill = computed(() => demoMode && Boolean(setup.value.avatar) && setup.value.avatar.render === 'lipsync')
const demoNote = ref('') // demo mode: spoken answers are recorded in the page but not transcribed
const isSprite = computed(() => Boolean(setup.value.avatar) && setup.value.avatar.render === 'sprite')
const isPixel = computed(() => Boolean(setup.value.avatar) && setup.value.avatar.render === 'pixel')
const isPuppet = computed(() => Boolean(setup.value.avatar) && setup.value.avatar.render === 'puppet')
// a puppet rig is built by controller/make_puppet_avatar.py into public/avatars/<avatar id>-puppet/
// over an exam background, avatars that can be drawn see-through are (pixel, sprite, cut-out puppet)
const avatarCutout = computed(() => Boolean(setup.value.background && setup.value.avatar && setup.value.avatar.cutout))
const puppetRig = computed(() => (isPuppet.value ? `${import.meta.env.BASE_URL}avatars/${setup.value.avatar.id}-puppet/` : ''))
const avatarMove = ref(null) // { name, seq }: the move picked for the line just started (presentation only)
// Synthetic personas say so on screen (box contract section 8). The avatar's own disclosure text wins; synthetic
// true, or a prof_duke avatar whose setup did not pass the flags through, gets the standard line. Only an explicit
// disclosure false turns it off.
const DISCLOSURE = 'AI-generated persona, not a real person'
const disclosure = computed(() => {
  const avatar = setup.value.avatar
  if (!avatar || avatar.disclosure === false) return ''
  if (typeof avatar.disclosure === 'string' && avatar.disclosure.trim()) return avatar.disclosure.trim()
  const synthetic = avatar.synthetic === true || /^prof_duke/.test(String(avatar.id || '')) || /^prof_duke/.test(String(avatar.backend_avatar_id || ''))
  return synthetic ? DISCLOSURE : ''
})
const persona = ref('Examiner')
const firstName = ref('')
const lastName = ref('')
const jacNumber = ref('')
const studentValid = computed(() => Boolean(firstName.value.trim() && lastName.value.trim() && /^[0-9]{9}$/.test(jacNumber.value)))
const onJacInput = (event) => {
  jacNumber.value = event.target.value.replace(/\D/g, '').slice(0, 9) // digits only, nine at most
  event.target.value = jacNumber.value
}
const resumeInfo = ref(null) // the server found this student's unfinished session for this exam
// the time allowed per session: the server's deadline, counted down here once a second
const deadlineAt = ref(null)
const clockNow = ref(Date.now())
let clockTimer = null
let timeUpSent = false
const secondsLeft = computed(() => (deadlineAt.value === null ? null : Math.max(0, Math.ceil((deadlineAt.value - clockNow.value) / 1000))))
const timeLeftLabel = computed(() => {
  if (secondsLeft.value === null || phase.value === 'done') return ''
  const m = Math.floor(secondsLeft.value / 60)
  return `${m}:${String(secondsLeft.value % 60).padStart(2, '0')}`
})
function tickClock() {
  clockNow.value = Date.now()
  if (waiting.value) waitSeconds.value += 1 // how long the student has been waiting, for the waiting line
  if (secondsLeft.value !== 0 || timeUpSent || !sessionId.value || phase.value === 'done') return
  timeUpSent = true // the server closes the session; send what was said if the student is mid-answer
  if (recordingAtExamEnd()) examTimeUp()
  else if (draft.value) {
    if (phase.value === 'reviewing' && !busy.value && !draftRetry.value) submitDraft()
    else timeUpSent = false // keep a disconnected or failed draft until it can be acknowledged
  }
  else if (audioPending) timeUpSent = false // a recording whose reply was lost waits for Send my answer again
  else if (!busy.value) send(() => api.end(sessionId.value))
  else timeUpSent = false // a request is in flight; try again on the next tick
}
// The whole exam's time ran out while a recording was running (Codex council re-vote 2, 2026-11-24). Until then the
// page sent End straight away when the hands-free gate had not reported speech, the phase change closed the microphone
// and the recording was thrown away; a held answer button was sent as an ordinary answer. Now the turn-bound recording
// is finished and sent first, as a timed-out spoken answer for its own turn (its submission id and turn guard, and
// gate_unheard when the gate never heard speech). The gateway saves an answer that arrives after the deadline while the
// session is still open, then closes the exam (interview.py time_up), so that reply ends the exam by itself. End is sent
// only after it: by the next tick when the reply left the exam open, never while a recording whose reply was lost waits
// for "Send my answer again". The wait is bounded, but the bound is not permission to drop the recording (Codex
// council re-vote 3, "end-discards", 2026-11-24): after EXAM_END_UPLOAD_MS End is sent while the upload keeps running
// and the recording stays kept (audioPending). The gateway's End waits (up to 90 s, interview.py _wait_for_uploads)
// for an upload it has already received, so that upload saves its turn first and its own reply still decides. Only
// if the upload has no reply after End and another EXAM_END_UPLOAD_MS is its fetch aborted; that counts as a lost reply,
// so the recording is kept for "Send my answer again", and the resend is answered from the saved turn (submission id
// replay). The edge buffers the whole recording before the gateway sees it, so on slow Wi-Fi End can reach the gateway
// first and close the session with nothing in flight (round-3 verifier MAJOR). The gateway then saves the upload as a
// late answer for the turn that was open at the close (interview.py _late, within LATE_ANSWER_GRACE_SECONDS); one it
// cannot add is refused with code exam_closed, and the page keeps that recording too (from source).
const EXAM_END_UPLOAD_MS = 20000
function recordingAtExamEnd() {
  if (handsFree.value) return Boolean(voiceRun) && (phase.value === 'recording' || recorderOn.value)
  return phase.value === 'recording'
}
async function examTimeUp() {
  let timer
  const bound = () => new Promise((resolve) => { timer = setTimeout(() => resolve(true), EXAM_END_UPLOAD_MS) })
  const upload = (handsFree.value ? finishHandsFree(true) : stopRecording(true)).then(() => false, () => false)
  const timedOut = await Promise.race([upload, bound()])
  clearTimeout(timer)
  if (!timedOut) { timeUpSent = false; return } // the reply decides; the next tick ends an exam it left open
  if (!mounted || !sessionId.value || phase.value === 'done') return
  const pending = audioPending
  if (!pending) { endSession(); return } // the recorder never stopped, so no recording was sent (KI-48 (4))
  pending.endSent = true // the upload keeps running and the recording stays kept until the gateway acknowledges it
  try { await api.end(pending.session) } catch { /* the upload's reply, or Send my answer again, still decides */ }
  const noReply = await Promise.race([upload, bound()])
  clearTimeout(timer)
  if (noReply && audioPending === pending) pending.abort?.abort() // a lost reply: kept for "Send my answer again"
}
// The time limit per answer. Separate from the exam clock above: it counts down only during the
// student's turn (listening or recording), pauses while the examiner speaks or an answer is processed,
// and starts full for each new line from the examiner. "Repeat the question" and a retry after nothing
// was heard keep the time left. When it runs out, what the student has is sent as a timed-out answer.
const answerLimitMs = computed(() => (setup.value.timeLimit ? setup.value.timeLimit * 1000 : 0))
const answerMsLeft = ref(0)
const answerTimeUpNote = ref('')
let answerTimingOut = false
let answerClockTimer = null
let answerLastTick = 0
// paused while the student reviews a recording (Submit or Redo); a redo starts it again from full
const answerClockRunning = computed(() => answerLimitMs.value > 0 && (phase.value === 'listening' || phase.value === 'recording')
  && !(board.value && board.value.choosing)) // picking a card is not answer time
const answerSecondsLeft = computed(() => Math.max(0, Math.ceil(answerMsLeft.value / 1000)))
const answerClockText = computed(() => `${Math.floor(answerSecondsLeft.value / 60)}:${String(answerSecondsLeft.value % 60).padStart(2, '0')}`)
const answerPct = computed(() => (answerLimitMs.value ? Math.min(100, (answerMsLeft.value / answerLimitMs.value) * 100) : 0))
const answerLimitText = computed(() => {
  const sec = setup.value.timeLimit || 0
  if (sec < 60) return `${sec} seconds`
  const min = Math.round(sec / 60)
  return `${min} minute${min === 1 ? '' : 's'}`
})
// screen readers hear the answer time only at a few points, not every second
const answerAnnounce = computed(() => (answerClockRunning.value && [30, 10].includes(answerSecondsLeft.value) ? `${answerSecondsLeft.value} seconds left for this answer.` : ''))

function resetAnswerClock() {
  answerMsLeft.value = answerLimitMs.value
}

function tickAnswerClock() {
  const t = Date.now()
  const elapsed = t - answerLastTick
  answerLastTick = t
  // reviewing a recording: the answer clock is paused and the review clock runs; when it ends, the answer is submitted
  if (phase.value === 'reviewing' && draft.value) {
    if (busy.value || draftRetry.value) return
    reviewMsLeft.value = Math.max(0, reviewMsLeft.value - elapsed)
    if (reviewMsLeft.value === 0) submitDraft()
    return
  }
  if (!answerClockRunning.value || answerTimingOut) return
  answerMsLeft.value = Math.max(0, answerMsLeft.value - elapsed)
  if (answerMsLeft.value === 0) answerTimeUp()
}

async function answerTimeUp() {
  if (answerTimingOut || !sessionId.value) return
  answerTimingOut = true
  answerTimeUpNote.value = 'Time ran out for that answer. What you had so far was sent, and the exam is moving on.'
  try {
    if (phase.value === 'recording') {
      await stopRecording(true)
    } else if (handsFree.value && voiceRun && recorderOn.value) {
      // hands-free and the microphone is recording, though the speech gate may not have heard the student start:
      // the recording is sent as a timed-out spoken answer, never thrown away for an empty typed one (council, 2026-11-24)
      await finishHandsFree(true)
    } else if (phase.value === 'reviewing' && draft.value) {
      await submitDraft(true) // the recording being reviewed is what they had
    } else {
      const text = typed.value.trim()
      typed.value = ''
      heard.value = text
      lastInput.value = 'typed'
      await send(typedRequest(text, true))
    }
  } finally {
    answerTimingOut = false
  }
}
const consent = ref(false)
const privacy = ref(null)
const documentOpen = ref(false)
const confirming = ref(false)
const alternative = ref(false)
const typedSignature = ref('')
const ageAttested = ref(false)
const sessionConsent = ref(false)
const confirmHeading = ref(null)
const liveHeading = ref(null) // the hidden heading of the exam itself: focus moves to it once the exam has started
let informationAcceptedAt = null
const alternativeNote = ref(null)
function chooseAlternative() {
  microphone.cancel()
  voice.cancel()
  link.disconnect()
  directSpeech.stop()
  alternative.value = true
  confirming.value = false
  sessionConsent.value = false
  consent.value = false
  informationAcceptedAt = null
  phase.value = 'intro'
  nextTick().then(() => alternativeNote.value?.scrollIntoView?.({ block: 'center' })) // the note is at the foot of the card
}
// choosing the exam after all (ticking the consent box again, or Continue) takes the alternative-format note away
watch(consent, (ticked) => { if (ticked) alternative.value = false })
const busy = ref(false)
const error = ref('')
// an error on the intro card is brought into view: the card is long and the message sits at its foot
const introError = ref(null)
watch(error, async (message) => {
  if (!message || phase.value !== 'intro') return
  await nextTick()
  introError.value?.scrollIntoView?.({ block: 'center' })
})
// Why Continue is greyed (missingSteps in studentGuards.js): the same list disables the button and is shown under it.
const missing = computed(() => missingSteps({
  examLoaded: Boolean(privacy.value) && !setupFailed.value,
  hasQuestions: setup.value.questions !== 0,
  needsIdentity: true,
  firstNameOk: Boolean(firstName.value.trim()),
  lastNameOk: Boolean(lastName.value.trim()),
  jacOk: /^[0-9]{9}$/.test(jacNumber.value),
  documentOpen: documentOpen.value || consent.value, // once the box is ticked the information was opened
  consentTicked: consent.value,
  signatureOk: typedSignature.value.trim().length >= 2,
  ageOk: ageAttested.value
}))
const videoEl = ref(null)
const videoReady = ref(false)
const sessionId = ref(null)
const caption = ref('')
const heard = ref('')
const lastInput = ref('spoken') // 'typed' after a typed answer: its echo reads "You typed" and shows even with the transcript off
const typed = ref('')
const typedDetails = ref(null) // the "Type your answer instead" block of the hold-to-answer desk
const progress = ref({ n: 0, total: 0 })
// Index cards mode: the table from the server (null in other modes) and the card being flipped right now
const board = ref(null)
const revealing = ref(null)
// the student's own display choices for the cards: kept only in this page, never sent or saved, reset for the next student
const cardContrast = ref(false)
const cardLarge = ref(false)
const choosingCard = computed(() => Boolean(board.value && board.value.choosing && sessionId.value && !busy.value && revealing.value == null
  && ['speaking', 'listening'].includes(phase.value)))
const currentCard = computed(() => (board.value && board.value.current ? board.value.cards[board.value.current - 1] : null))
const voiceStarted = ref(false) // false while the avatar's next line is still being synthesized
let closing = false
let watchToken = 0
// the Live switch asks before reloading while a session runs: from Begin until it is done
watch(phase, (next) => {
  waitSeconds.value = 0 // each wait is counted from its own start
  examActive.value = next !== 'intro' && next !== 'done'
  if (next === 'done') confirmingEnd.value = false
})
const microphone = createMicrophone()
let mounted = true
// Waiting is shown, never left blank: while the examiner starts (connecting) or prepares its next step
// (transcribing) the status line comes from waitingText (studentGuards.js), which changes as the wait gets longer,
// and three dots move beside it. waitSeconds counts the seconds in the current wait (tickClock adds, a phase change resets).
const waitSeconds = ref(0)
const waiting = computed(() => phase.value === 'transcribing' || phase.value === 'connecting')

// ---- derived display state: the answer button, progress bar, frame, avatar state and status line ----
const canAnswer = computed(() => Boolean(sessionId.value) && !busy.value && phase.value === 'listening' && (directAudio.value || link.state.value === 'connected')
  && !(board.value && board.value.choosing)) // index cards: flip a card before answering
const progressPct = computed(() => (progress.value.total ? Math.round(((progress.value.n - 1) / progress.value.total) * 100) : 0))
const frameClass = computed(() => ({
  speaking: phase.value === 'speaking',
  listening: ['listening', 'recording', 'reviewing'].includes(phase.value),
  thinking: phase.value === 'transcribing'
}))
// what the sprite acts out: talk while the voice plays, listen during the student's turn, think while
// the examiner is preparing its next line (transcribing, or speech not started yet)
const spriteState = computed(() => {
  if (phase.value === 'speaking') return voiceStarted.value ? 'talk' : 'think'
  if (['listening', 'recording', 'reviewing'].includes(phase.value)) return 'listen'
  if (phase.value === 'transcribing') return 'think'
  return 'idle'
})
const frameLabel = computed(() => (choosingCard.value ? 'Pick a card' : {
  connecting: 'Connecting',
  speaking: voiceStarted.value ? 'Speaking' : 'Getting ready',
  listening: 'Your turn',
  recording: 'Listening',
  reviewing: 'Your turn',
  transcribing: 'Thinking',
  done: 'Finished'
}[phase.value] || ''))
// "We heard" shows the transcript only when the professor allows it; the nothing-heard notice is not a transcript
const NOTHING_HEARD = 'Nothing was heard. Hold the button and try again, a little closer to the microphone.'
const NOTHING_HEARD_HANDS_FREE = 'Nothing was heard. Answer again, a little closer to the microphone.'
const nothingHeard = computed(() => (handsFree.value ? NOTHING_HEARD_HANDS_FREE : NOTHING_HEARD))
// A typed answer is the student's own text, not a transcript, so it is echoed back whatever the professor chose.
const heardVisible = computed(() => Boolean(heard.value) && phase.value !== 'reviewing' &&
  (setup.value.showTranscript || heard.value === nothingHeard.value || lastInput.value === 'typed'))
const statusText = computed(() => (choosingCard.value ? 'Pick any card on the table to turn it over. You answer its question, then one follow-up.' : handsFree.value && HANDS_FREE_STATUS[phase.value] ? HANDS_FREE_STATUS[phase.value]() : {
  connecting: waitingText('connecting', waitSeconds.value),
  speaking: voiceStarted.value
    ? 'Listen to the examiner. You can start answering once they finish.'
    : 'The examiner is about to speak. This can take a few seconds.',
  listening: demoMode ? 'Your turn. Type your answer, or hold the button to answer out loud.' : 'Your turn. Hold the button and answer out loud.',
  recording: 'Listening. Release when you are done.',
  reviewing: setup.value.showTranscript
    ? 'Listen back and check the text. Submit it, or record it again.'
    : 'Listen back to your answer. Submit it, or record it again.',
  transcribing: waitingText('transcribing', waitSeconds.value),
  done: 'The exam is over.'
}[phase.value]) || '')
const HANDS_FREE_STATUS = {
  speaking: () => (voiceStarted.value
    ? 'Listen to the examiner. Your microphone turns on when they finish.'
    : 'The examiner is about to speak. This can take a few seconds.'),
  listening: () => (micFailed.value ? 'The microphone is not available. Try it again, or type your answer.' : 'Your turn. Just answer out loud.'),
  recording: () => 'Listening. Pause for 2 seconds, or press I\'m done, when you have finished.'
}

// ---- setup and interview flow: load the setup, Begin, then wait out each spoken line ----
// loadingSetup: true until the first answer (the card shows "Loading your exam." meanwhile). setupFailed: the last
// load failed; the alert at the top of the card offers Try again and the form under it is disabled.
const loadingSetup = ref(true)
const setupFailed = ref(false)
const setupError = ref('')
const setupAlert = ref(null)
async function showSetupAlert() {
  await nextTick()
  setupAlert.value?.scrollIntoView?.({ block: 'center' })
}
// ---- the student picks the course and exam first (studentGuards.js; the server checks the choice again) ----
// examChoice is sent with the preview, the check on Continue and the start. null means the professor's saved
// Setup, which is what a server with one exam, an older gateway and Demo mode use.
const examChoices = ref([])
const choosingExam = ref(false)
const pickedCourse = ref('')
const pickedExam = ref('')
const examChoice = ref(null)
const pickableCourses = computed(() => examCourses(examChoices.value))
const courseExams = computed(() => examsOf(examChoices.value, pickedCourse.value))
function pickCourse() {
  const first = courseExams.value[0]
  pickedExam.value = first ? first.exam_id : ''
}
async function loadExams() {
  let list = null
  try { list = await api.studentExams() } catch { list = null } // Demo mode or an older gateway: the saved Setup
  examChoices.value = examRows(list)
  const start = startingChoice(list)
  if (!needsExamChoice(list) || !start) return loadSetup()
  pickedCourse.value = start.course_id
  pickedExam.value = start.exam_id
  loadingSetup.value = false
  choosingExam.value = true
}
async function confirmExam() {
  if (!pickedCourse.value || !pickedExam.value) return
  examChoice.value = { course_id: pickedCourse.value, exam_id: pickedExam.value }
  error.value = ''
  choosingExam.value = false
  await loadSetup()
}
function changeExam() {
  if (busy.value) return
  confirming.value = false
  resumeInfo.value = null
  error.value = ''
  choosingExam.value = true
}
async function loadSetup() {
  loadingSetup.value = true
  try {
    const [s, notice] = await Promise.all([api.setup(examChoice.value), api.consentDocument()])
    privacy.value = notice
    directAudio.value = s.audio_transport === 'browser'
    setup.value = {
      revision: s.revision,
      title: s.exam.title,
      course: s.course.code || s.course.title,
      mode: s.mode.id,
      boardSize: s.board_size || 0,
      modeLabel: s.mode.label,
      modeNote: s.mode.ready ? '' : `${s.mode.label} is a placeholder and runs like an oral exam for now.`,
      questions: s.questions,
      sample: s.sample,
      avatar: s.avatar,
      timeLimit: s.time_limit_seconds,
      sessionMinutes: s.session_minutes || null,
      identityCheck: s.identity_check || 'off',
      redosAllowed: Number(s.redos_allowed || 0),
      // the professor's choice; a gateway that predates the setting always showed the transcript
      showTranscript: s.show_transcript_to_student !== false,
      // hold to talk unless the professor chose hands-free (a gateway that predates the setting is hold to talk)
      answerStyle: s.answer_style === 'hands_free' ? 'hands_free' : 'hold',
      background: s.background || null,
      backgroundSoft: Boolean(s.background_soft)
    }
    if (s.background) new Image().src = s.background.image_url // load it while the student reads the intro
    persona.value = s.avatar.name
    setupFailed.value = false
    setupError.value = ''
    return s
  } catch (e) {
    setupFailed.value = true
    setupError.value = e.message
  } finally {
    loadingSetup.value = false
  }
  showSetupAlert()
}

function apply(state) {
  if (state.question_number !== lastQuestionNumber) { // a new question gets its own redos (follow-ups share them)
    lastQuestionNumber = state.question_number
    redosLeft.value = setup.value.redosAllowed
  }
  sessionId.value = state.session_id
  if (state.audio_token) audioToken = state.audio_token
  audioTurn = state.audio_turn
  caption.value = state.utterance || caption.value
  progress.value = { n: state.question_number, total: state.question_total }
  board.value = state.board || null
  persona.value = state.persona || persona.value
  if (state.move && state.move.name) avatarMove.value = { ...state.move }
  closing = Boolean(state.done)
  endedReason.value = state.ended_reason || null // why the exam ended, for the end screen (Demo mode sends none)
  if (state.seconds_left !== undefined && state.seconds_left !== null) deadlineAt.value = Date.now() + state.seconds_left * 1000
  if (state.done) deadlineAt.value = null
  if (state.done) { microphone.cancel(); voice.cancel() }
}

async function waitForVideo(ms = 20000) {
  const started = Date.now()
  while (!videoReady.value && Date.now() - started < ms) await sleep(150)
  if (!videoReady.value) throw new Error('No video arrived. Check the connection and retry.')
}

// One message for one event: a pause with its own reason shows that reason; a plain lost connection shows
// pausedNote (the paused paragraphs render only while error is empty), never both. The note names the button that
// is on screen: reconnectLabel is the text of the Reconnect button in both layouts.
const reconnectLabel = computed(() => (draft.value ? 'Reconnect to review answer'
  : unsentAnswer.value ? 'Send my answer again' : 'Reconnect and repeat the question'))
const pausedNote = computed(() => `The connection to the examiner was lost. Your answers so far are saved and the exam clock keeps running. Press "${reconnectLabel.value}" to continue.`)
// why Send answer is greyed beside the typed-answer box (sendHintText in studentGuards.js): true for the phase
const sendHint = computed(() => sendHintText({ phase: phase.value, canAnswer: canAnswer.value, choosing: choosingCard.value }))
function pauseMedia(message) {
  if (phase.value === 'intro' || phase.value === 'done') return
  watchToken += 1
  microphone.cancel()
  voice.cancel()
  directSpeech.stop()
  phase.value = 'paused'
  error.value = message || ''
}

watch(link.state, (state) => {
  if (state === 'failed' && sessionId.value && !closing) pauseMedia()
})

async function recoverMedia() {
  if (busy.value) return
  if (audioPending && audioPending.session === sessionId.value) return resendAudio() // before a reconnect repeats the line
  busy.value = true
  try {
    let state
    if (directAudio.value) state = await api.repeat(sessionId.value)
    else {
      const backend = await link.connect(videoEl.value, !isStatic.value ? setup.value.avatar.backend_avatar_id : null)
      state = await api.reconnect(sessionId.value, backend)
    }
    apply(state)
    error.value = ''
    busy.value = false
    if (draft.value) {
      phase.value = 'reviewing'
      return // reconnect never replaces an answer waiting for Submit or Redo
    }
    afterSpeech()
  } catch (e) {
    busy.value = false
    pauseMedia(e.message)
  }
}

// The avatar is speaking once audio frames flow and stops when they go quiet. Open the student's
// turn after TURN_QUIET_MS of quiet that follows speech (1100 ms until 2026-11-11: the owner asked for the
// microphone to open as soon as the examiner is done; long enough still to ride over a short gap between
// two sentences of one line). If speech never starts (a slow first
// sentence), open the turn after a long wait rather than trapping the student.
const TURN_QUIET_MS = 500
const TURN_POLL_MS = 150
async function afterSpeech() {
  if (closing && !directAudio.value && link.state.value !== 'connected') { phase.value = 'done'; return }
  const token = ++watchToken
  phase.value = 'speaking'
  voiceStarted.value = false
  if (directAudio.value) {
    try {
      const completed = await directSpeech.play(videoEl.value, caption.value, () => { voiceStarted.value = true })
      if (completed && token === watchToken) phase.value = closing ? 'done' : 'listening'
    } catch (e) {
      if (token === watchToken) {
        error.value = `The question audio could not be played: ${e.message}. Use Repeat to retry.`
        if (closing) phase.value = 'done'
        else pauseMedia(error.value)
      }
    }
    return
  }
  let spoke = false
  let quietSince = null
  const started = Date.now()
  while (token === watchToken) {
    let speaking
    try { speaking = await link.isSpeaking() } catch (e) { pauseMedia(e.message); return }
    if (speaking) {
      spoke = true
      voiceStarted.value = true
      quietSince = null
    } else if (spoke) {
      quietSince = quietSince || Date.now()
      if (Date.now() - quietSince > TURN_QUIET_MS) break
    } else if (Date.now() - started > 45000) {
      pauseMedia('The question audio did not start. Reconnect and repeat it before answering.')
      return
    }
    await sleep(TURN_POLL_MS)
  }
  if (token !== watchToken) return
  if (closing) {
    phase.value = 'done'
    setTimeout(() => link.disconnect(), 1500)
  } else {
    phase.value = 'listening'
  }
}

async function continueToConfirmation() {
  if (!consent.value || !privacy.value || !studentValid.value || busy.value) return
  // check the details now, not after consent: the same check runs again on the server at Start
  busy.value = true
  error.value = ''
  try {
    // the professor's demo checks no class list and counts no attempt: the server skips both for a demo
    const check = professorDemo ? {} : await api.checkStudent({ first_name: firstName.value.trim(), last_name: lastName.value.trim(), jac_number: jacNumber.value }, examChoice.value)
    resumeInfo.value = check.resume || null
  } catch (e) {
    error.value = e.message
    return
  } finally {
    busy.value = false
  }
  informationAcceptedAt = new Date().toISOString()
  sessionConsent.value = false
  alternative.value = false
  confirming.value = true
  await nextTick()
  confirmHeading.value?.focus()
}

function downloadPrivacy() {
  if (!privacy.value) return
  const url = URL.createObjectURL(new Blob([`${privacy.value.title}\nVersion: ${privacy.value.version}\n\n${privacy.value.text}`], { type: 'text/plain;charset=utf-8' }))
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `SprintForge-consent-${privacy.value.version}.txt`
  anchor.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

async function begin() {
  if (!studentValid.value || !consent.value || !sessionConsent.value || !ageAttested.value || typedSignature.value.trim().length < 2 || !confirming.value || !privacy.value || !informationAcceptedAt || busy.value) return
  busy.value = true
  error.value = ''
  phase.value = 'connecting'
  await nextTick()
  try {
    const previous = setup.value.revision
    const latest = await loadSetup()
    if (!latest) { // the alert at the top of the card says what happened and offers Try again
      busy.value = false
      phase.value = 'intro'
      showSetupAlert()
      return
    }
    if (previous !== latest.revision) {
      confirming.value = false
      sessionConsent.value = false
      throw new Error('The professor changed this exam setup. Review the updated preview before starting.')
    }
    const lipsync = !isStatic.value
    videoReady.value = false
    await nextTick()
    let backendSession = null
    if (!directAudio.value) {
      backendSession = await link.connect(videoEl.value, lipsync ? setup.value.avatar.backend_avatar_id : null)
      if (lipsync && !demoMode) await waitForVideo()
    }
    if (!mounted) { link.disconnect(); return }
    if (!directAudio.value && link.state.value !== 'connected') throw new Error('The connection to the examiner was lost. Retry before starting.')
    const state = await (professorDemo ? api.demoStart : api.start)({ backend_session: backendSession, setup_revision: setup.value.revision, ...(examChoice.value ? { exam: examChoice.value } : {}), student: { first_name: firstName.value.trim(), last_name: lastName.value.trim(), jac_number: jacNumber.value }, consent: {
      document_version: privacy.value.version,
      information_accepted: true,
      information_accepted_at: informationAcceptedAt,
      start_confirmed: true,
      typed_name: typedSignature.value.trim(), age_attested: ageAttested.value
    } })
    apply(state)
    resetAnswerClock()
    busy.value = false
    nextTick().then(() => liveHeading.value?.focus()) // the Start button is gone: keep keyboard focus in the exam
    afterSpeech()
  } catch (e) {
    busy.value = false
    // the server's "no visible questions yet" is written for the professor; the student gets what to do
    error.value = /no visible questions/i.test(e.message) ? 'This exam is not ready yet. Ask your professor.' : e.message
    link.disconnect()
    phase.value = 'intro'
  }
}

async function send(request, { keepAnswerClock = false, draftSubmission = false, restoreTyped = '', pending = null } = {}) {
  if (directAudio.value) {
    watchToken += 1
    directSpeech.stop()
  }
  busy.value = true
  error.value = ''
  phase.value = 'transcribing'
  try {
    const state = await request()
    if (draftSubmission) clearDraft() // only the server's acknowledgement releases the local recording
    if (pending) releaseAudio(pending) // the same for a recording sent straight away
    if (state.nothing_heard) {
      heard.value = nothingHeard.value
      lastInput.value = 'spoken'
      busy.value = false
      phase.value = 'listening'
      return
    }
    // a typed answer's echo stays until the next answer starts, also when the reply carries no transcript
    if (state.transcript !== undefined && !(lastInput.value === 'typed' && !state.transcript)) heard.value = state.transcript
    demoNote.value = state.demo_note || ''
    apply(state)
    if (!keepAnswerClock) resetAnswerClock()
    busy.value = false
    if (state.draft_replayed && state.done) {
      phase.value = 'done'
      link.disconnect()
      return // the final answer was already saved; its closing audio need not play again
    }
    if (!directAudio.value && link.state.value !== 'connected' && !closing) { pauseMedia(); return }
    afterSpeech()
  } catch (e) {
    busy.value = false
    error.value = e.message
    if (e.code === 'stale_turn') { // the answer was saved already and the exam moved on: catch up, never resend it
      typedPending = null
      if (pending) releaseAudio(pending)
      if (draftSubmission) clearDraft() // the gateway dropped a held recording whose turn is over
      heard.value = ''
      busy.value = false
      return recoverMedia()
    }
    if (restoreTyped && !typed.value) { // a typed answer that was not sent goes back into the box, in view
      typed.value = restoreTyped
      heard.value = ''
      if (handsFree.value) typing.value = true
      else if (typedDetails.value) typedDetails.value.open = true
    }
    if (pending && audioPending === pending) {
      if (lostReply(e)) return keepAudio(e.message) // it may have been saved: the same submission is sent again
      // the exam closed without it (End reached the gateway before the edge had the whole recording): nothing was
      // saved, so the recording stays kept for "Send my answer again" and the page does not end itself over it
      if (e.code === 'exam_closed') return keepAudio(e.message)
      releaseAudio(pending) // the gateway answered and refused it, so sending it again would not help
      if (pending.endSent) return endSession() // End was sent (examTimeUp) and the exam closed: end here too
    }
    if (draftSubmission && draft.value) {
      draftRetry.value = true // no automatic retry loop after a network/server error
      error.value = `Your recording is kept. Retry Submit or Redo after reconnecting. ${e.message}`
      if (!directAudio.value && link.state.value !== 'connected') pauseMedia(error.value)
      else phase.value = 'reviewing'
      return
    }
    if (answerLimitMs.value && answerMsLeft.value === 0) answerMsLeft.value = 10000 // a failed send must not leave a turn with no time
    if (!directAudio.value && link.state.value !== 'connected') pauseMedia(e.message)
    else phase.value = 'listening'
  }
}

// Index cards: the student flipped a card. It turns over on the table, then the examiner reads its question.
async function flipCard(number) {
  if (!choosingCard.value) return
  revealing.value = number
  watchToken += 1 // stop waiting on the "pick a card" line: the student already picked
  if (directAudio.value) directSpeech.stop()
  busy.value = true
  error.value = ''
  answerTimeUpNote.value = ''
  heard.value = ''
  try {
    lastInput.value = 'spoken'
    const state = await api.flipCard(sessionId.value, number)
    apply(state)
    resetAnswerClock()
    busy.value = false
    setTimeout(() => { if (revealing.value === number) revealing.value = null }, 1300) // let the flip be seen, then show the examiner
    if (!directAudio.value && link.state.value !== 'connected' && !closing) { pauseMedia(); return }
    afterSpeech()
  } catch (e) {
    busy.value = false
    revealing.value = null
    error.value = e.message
  }
}

async function startRecording() {
  if (!canAnswer.value || phase.value === 'recording') return
  if (phase.value === 'speaking') {
    watchToken += 1 // stop waiting for the avatar: the student is answering over it
    if (directAudio.value) directSpeech.stop()
    else link.interrupt()
  }
  try {
    if (!await microphone.start() || !mounted) return
    markRecordingStart()
    phase.value = 'recording'
    error.value = ''
    answerTimeUpNote.value = ''
    clearTypedEcho()
  } catch (e) {
    error.value = 'The microphone is not available. Allow microphone access, or type your answer.'
  }
}

async function stopRecording(timedOut = false) {
  timedOut = timedOut === true // pointer and key handlers pass an event here
  if (handsFree.value) return finishHandsFree(timedOut)
  if (phase.value !== 'recording') { if (phase.value !== 'transcribing') microphone.cancel(); return }
  phase.value = 'transcribing' // pauses the answer clock right away, so it cannot run out while the recording closes
  const blob = await microphone.finish()
  if (!blob || !mounted || phase.value === 'paused') return
  if (blob.size < 3000) {
    if (timedOut) { // almost nothing was recorded before the answer time ran out: send the typed draft, if any
      const text = typed.value.trim()
      typed.value = ''
      return send(typedRequest(text, true))
    }
    phase.value = 'listening'
    error.value = 'That was too short. Hold the button the whole time you talk.'
    return
  }
  // review only while a redo is still possible; with none left there is nothing to decide, so it is submitted now
  if (!timedOut && setup.value.redosAllowed > 0 && redosLeft.value > 0 && secondsLeft.value !== 0) return reviewRecording(blob)
  const pending = keepPending(blob, { timedOut })
  return send(audioRequest(pending), { pending })
}

// The answer under review: the gateway holds the recording in memory until Submit or Redo. The student has
// a short review time (30 seconds, set by the gateway) so a paused answer clock cannot be used to look things up.
const draft = ref(null) // { id, transcript, redosLeft, url, reviewMs }
const draftRetry = ref(false)
const reviewMsLeft = ref(0)
const redosLeft = ref(0) // for the current question, kept in step with what the gateway reports
let lastQuestionNumber = null
const reviewSecondsLeft = computed(() => Math.max(0, Math.ceil(reviewMsLeft.value / 1000)))
const reviewPct = computed(() => (draft.value && draft.value.reviewMs ? Math.min(100, (reviewMsLeft.value / draft.value.reviewMs) * 100) : 0))

function clearDraft() {
  if (draft.value && draft.value.url) URL.revokeObjectURL(draft.value.url)
  draft.value = null
  draftRetry.value = false
}

async function reviewRecording(blob, resent = null) {
  const pending = resent || keepPending(blob, { draft: true })
  busy.value = true
  error.value = ''
  phase.value = 'transcribing'
  try {
    const state = await api.answerDraft(pending.session, pending.blob, guardOf(pending))
    busy.value = false
    // A resend that hears nothing may be the upload whose draft is still being held (its reply was lost, Codex
    // council re-vote 2026-11-24): keep the recording for one more send instead of stranding that draft. A second
    // nothing_heard for the same submission is the gateway's answer (it checks under its lock that it holds no
    // draft for it), so the turn is handed back then.
    if (state.nothing_heard && resent && !pending.unheard) {
      pending.unheard = true
      return keepAudio('Nothing was heard in the copy that arrived.')
    }
    releaseAudio(pending)
    if (state.nothing_heard) {
      heard.value = nothingHeard.value
      lastInput.value = 'spoken'
      phase.value = 'listening'
      return
    }
    redosLeft.value = state.redos_left
    const reviewMs = (state.review_seconds || 30) * 1000
    draft.value = { id: state.draft_id, transcript: state.transcript, redosLeft: state.redos_left, url: URL.createObjectURL(pending.blob), reviewMs }
    reviewMsLeft.value = reviewMs
    phase.value = 'reviewing'
  } catch (e) {
    busy.value = false
    error.value = e.message
    if (e.code === 'stale_turn') { releaseAudio(pending); heard.value = ''; return recoverMedia() } // recorded for a turn that is over: catch up
    if (lostReply(e)) return keepAudio(e.message) // sent again with the same submission id, the gateway returns the same draft
    // the exam closed before it was held: a draft is never saved without Submit, so nothing was saved and the refusal
    // says the recording is kept in this window, which it is (until End releases it), as for any exam_closed upload
    if (e.code === 'exam_closed') return keepAudio(e.message)
    releaseAudio(pending)
    phase.value = 'listening'
  }
}

async function submitDraft(timedOut = false) {
  if (!draft.value || busy.value) return
  const id = draft.value.id
  heard.value = draft.value.transcript
  lastInput.value = 'spoken'
  await send(() => api.submitDraft(sessionId.value, id, timedOut === true), { draftSubmission: true })
}

async function redoAnswer() {
  if (!draft.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await api.redoDraft(sessionId.value, draft.value.id)
    redosLeft.value = result.redos_left
    clearDraft()
    heard.value = ''
    lastInput.value = 'spoken'
    resetAnswerClock() // a redo is a fresh take with the full answer time (the redo limit caps how often)
    phase.value = 'listening'
    busy.value = false
  } catch (e) {
    busy.value = false
    error.value = e.message
    if (e.code === 'stale_turn') { clearDraft(); heard.value = ''; return recoverMedia() } // its turn is over: catch up
    if (/review time is over/i.test(e.message)) submitDraft() // the server says time is up: submit it as it is
  }
}

// A typed answer carries a submission id and the turn it is for. When its reply is lost and the student sends the
// same text again, the retry keeps both, so the gateway replays the first result instead of answering the next question.
let typedPending = null
const newSubmissionId = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
function typedRequest(text, timedOut = false) {
  if (!typedPending || typedPending.text !== text || typedPending.session !== sessionId.value) {
    typedPending = { text, session: sessionId.value, turn: audioTurn, id: newSubmissionId() }
  }
  const mine = typedPending
  return () => api.answerText(sessionId.value, text, timedOut, { submissionId: mine.id, expectedTurn: mine.turn })
    .then((state) => { if (typedPending === mine) typedPending = null; return state })
}

// A recording names its turn and gets its own submission id the same way (2026-11-24): a recording that reaches the
// gateway after the exam moved on is refused (stale_turn), and one sent twice is saved once. The turn is the one on
// screen when the recording STARTED (markRecordingStart), so an exam that moves on while the student talks refuses it.
// Until the gateway acknowledges or refuses it, the page keeps the recording, its session, turn and submission id
// together (audioPending). When the reply is lost (no answer, or a 5xx) the page pauses with "Send my answer again"
// and sends that same submission: the gateway replays a saved answer, returns the same held draft, or saves it once.
let recordingTurn = null // { session, turn } when the current recording started
let audioPending = null // { blob, session, turn, id, timedOut, draft, gateUnheard } sent and not yet acknowledged
const unsentAnswer = ref(false) // audioPending is set (for the button's words)
function markRecordingStart() {
  recordingTurn = { session: sessionId.value, turn: audioTurn }
}
function keepPending(blob, { timedOut = false, draft = false, gateUnheard = false } = {}) {
  const turn = recordingTurn && recordingTurn.session === sessionId.value ? recordingTurn.turn : audioTurn
  recordingTurn = null
  audioPending = { blob, session: sessionId.value, turn, id: newSubmissionId(), timedOut: timedOut === true, draft,
    gateUnheard: gateUnheard === true, abort: typeof AbortController === 'function' ? new AbortController() : null }
  unsentAnswer.value = true
  return audioPending
}
function releaseAudio(pending) {
  if (audioPending !== pending) return
  audioPending = null
  unsentAnswer.value = false
}
const guardOf = (pending) => ({ submissionId: pending.id, expectedTurn: pending.turn, gateUnheard: pending.gateUnheard })
const audioRequest = (pending) => () => api.answerAudio(pending.session, pending.blob, pending.timedOut, guardOf(pending),
  pending.abort ? { signal: pending.abort.signal } : {})
// a reply that never arrived (status 0) or a server fault (5xx): the recording may have been saved, so it is kept
const lostReply = (e) => !(e && e.status >= 400 && e.status < 500)
function keepAudio(message) {
  busy.value = false
  pauseMedia(`Your recorded answer is kept in this window. Press "Send my answer again" to send it. ${message}`)
}
function resendAudio() {
  const pending = audioPending
  lastInput.value = 'spoken'
  if (pending.draft) return reviewRecording(pending.blob, pending)
  return send(audioRequest(pending), { pending })
}

function sendTyped() {
  const text = typed.value.trim()
  if (!text) return
  typed.value = ''
  heard.value = text
  lastInput.value = 'typed'
  demoNote.value = ''
  answerTimeUpNote.value = ''
  return send(typedRequest(text), { restoreTyped: text }) // a failed send puts the text back
}

// the next spoken answer starts: the echo of an earlier typed answer goes away
function clearTypedEcho() {
  if (lastInput.value !== 'typed') return
  heard.value = ''
  lastInput.value = 'spoken'
}

function repeat() {
  send(() => api.repeat(sessionId.value), { keepAnswerClock: true }) // repeating does not buy more answer time
}

// End exam asks first: one stray click must not end an exam the student cannot come back to. Keep going and the
// Escape key close the question; only "Yes, end the exam" ends it. Time running out does not come through here.
const confirmingEnd = ref(false)
const endedReason = ref(null)
const keepGoing = ref(null)
async function askEnd() {
  confirmingEnd.value = true
  await nextTick()
  keepGoing.value?.focus()
}
function confirmEnd() {
  confirmingEnd.value = false
  endSession()
}
function onEndKey(event) {
  if (event.key === 'Escape' && confirmingEnd.value) confirmingEnd.value = false
}
// a refresh or a closed tab in the middle of an exam: the browser asks first (only while an exam is running)
function warnBeforeLeaving(event) {
  if (!examActive.value) return
  event.preventDefault()
  event.returnValue = ''
}

function endSession() {
  microphone.cancel()
  voice.cancel()
  clearDraft() // an answer still under review is not submitted
  if (audioPending) releaseAudio(audioPending) // nor one whose reply was lost
  send(() => api.end(sessionId.value))
}

function restart() {
  window.location.reload()
}

// ---- the answer button and the space bar (hold to answer), and lifecycle ----
// The pointer is captured on press, so the release always reaches the button even when the mouse or finger has
// drifted off it: a recording can no longer be left running.
function onTalkDown(event) {
  try { event.currentTarget.setPointerCapture(event.pointerId) } catch { /* older browser */ }
  startRecording()
}
// Space or Enter held on the focused button works like holding it with the mouse
function onTalkKeyDown(event) {
  if (!event.repeat) startRecording()
}
// The space bar anywhere else on the page. spaceKeyAction (studentGuards.js) decides; when it says null the event
// is left alone, so Space still scrolls the intro, toggles a details summary and plays the review audio. During the
// exam a Space on the page itself never scrolls it ('swallow': only the browser's default is cancelled).
// spaceHeld: a page-level press asked for a recording and its release has not come yet. The release then always
// reaches stopRecording, which cancels a microphone that is still opening (a quick tap, or the permission prompt).
let spaceHeld = false
function onKey(event) {
  const target = event.target || {}
  const action = spaceKeyAction({
    code: event.code, repeat: event.repeat, type: event.type, tag: target.tagName,
    role: typeof target.getAttribute === 'function' ? target.getAttribute('role') : null,
    editable: target.isContentEditable === true, handsFree: handsFree.value, phase: phase.value, canAnswer: canAnswer.value,
    held: spaceHeld
  })
  if (!action) return
  event.preventDefault()
  if (action === 'swallow') return // the exam is on screen: Space does not scroll the page under the student
  spaceHeld = action === 'start'
  if (action === 'start') startRecording()
  else stopRecording()
}

onMounted(() => {
  loadExams() // the exam list first; with nothing to choose it loads the saved Setup straight away
  window.addEventListener('keydown', onKey)
  window.addEventListener('keyup', onKey)
  window.addEventListener('blur', cancelMicrophone)
  window.addEventListener('keydown', onEndKey)
  window.addEventListener('beforeunload', warnBeforeLeaving)
  clockTimer = setInterval(tickClock, 1000)
  answerLastTick = Date.now()
  answerClockTimer = setInterval(tickAnswerClock, 200)
})
onBeforeUnmount(() => {
  mounted = false
  microphone.cancel()
  voice.cancel()
  examActive.value = false
  clearInterval(clockTimer)
  clearInterval(answerClockTimer)
  clearDraft()
  watchToken += 1
  window.removeEventListener('keydown', onKey)
  window.removeEventListener('keyup', onKey)
  window.removeEventListener('blur', cancelMicrophone)
  window.removeEventListener('keydown', onEndKey)
  window.removeEventListener('beforeunload', warnBeforeLeaving)
  link.disconnect()
  directSpeech.stop()
})

function cancelMicrophone() {
  spaceHeld = false // the key's release may never reach a window that lost focus
  if (handsFree.value) return // no button to get stuck: switching windows does not throw away a hands-free answer
  microphone.cancel()
  if (phase.value === 'recording') {
    phase.value = 'listening'
    error.value = 'The recording stopped because this window lost focus. Hold the button and answer again.'
  }
}

// ---- hands-free answers (answer_style "hands_free"): no button, like a video call ----
// The microphone opens when the student's turn starts (listening) and closes before the examiner speaks again,
// so the examiner's voice is never recorded as an answer. Speech moves the phase to recording; a 2-second pause
// (voiceTurn.js) or I'm done ends the turn, and the answer is sent straight away (no review screen). A redo is
// asked for out loud and handled by the gateway. The answer clock runs while listening and recording, as before.
// The speech gate can miss a student (KI-43): I'm done is enabled whenever the recorder runs, and at the time limit
// the recording is sent as a timed-out spoken answer, so a turn the gate did not hear never loses what was said.
const handsFree = computed(() => !demoMode && setup.value.answerStyle === 'hands_free')
const micOn = ref(false)
const recorderOn = ref(false) // the hands-free recorder is running (voiceTurn onRecording), whether or not speech was heard
// I'm done works whenever something is being recorded: a student the speech gate did not hear can still send the answer
const canFinishHandsFree = computed(() => phase.value === 'recording' || (phase.value === 'listening' && recorderOn.value))
const typing = ref(false) // the Type instead box under the call bar
const micFailed = ref(false)
const voiceLevel = ref(0)
const levelScale = computed(() => (1 + Math.min(1, voiceLevel.value * 12) * 0.35).toFixed(3))
const micNotice = computed(() => (handsFree.value
  ? 'Your microphone turns on by itself during your turn, after the examiner finishes speaking, and turns off while the examiner speaks.'
  : 'Your microphone is used only while you hold the answer button.'))
const examBanner = computed(() => (handsFree.value
  ? 'You are speaking with a synthetic examiner. Submitted spoken answers are saved for professor review. Your microphone is on only during your turn.'
  : privacy.value?.ui?.exam_banner || 'You are speaking with a synthetic examiner. Submitted spoken answers are saved for professor review. Your microphone is used only while you hold the answer button.'))
const handsFreeLabel = computed(() => {
  if (phase.value === 'recording') return 'Listening'
  if (phase.value === 'listening') return micOn.value ? 'Your turn: go ahead' : 'Your turn'
  return 'Microphone off'
})
const voice = createVoiceTurn({
  onSpeechStart: () => {
    if (phase.value !== 'listening') return
    phase.value = 'recording'
    error.value = ''
    answerTimeUpNote.value = ''
    clearTypedEcho()
  },
  onLevel: (level) => { voiceLevel.value = level },
  onRecording: (on) => { recorderOn.value = on }
})
let voiceRun = null // the current turn: listen, then send what was said
let voiceTimedOut = false

function maybeListen() {
  if (!handsFree.value || voiceRun || micFailed.value || draft.value || audioPending || !mounted) return
  if (phase.value === 'listening' && canAnswer.value) listenHandsFree()
}

function listenHandsFree() {
  voiceTimedOut = false
  micOn.value = true
  markRecordingStart() // the microphone opens for this turn: a later turn refuses what is said now
  voiceRun = (async () => {
    try {
      const result = await voice.listen()
      micOn.value = false
      recorderOn.value = false
      voiceLevel.value = 0
      if (!result || !mounted || !sessionId.value) return
      if (!result.spoke) { // the speech gate never heard speech: the student was quiet, typing, or not heard by the gate
        const text = typed.value.trim()
        if (voiceTimedOut && text) { // the time ran out while the student typed: the typed draft is the answer
          typed.value = ''
          heard.value = text
          lastInput.value = 'typed'
          await send(typedRequest(text, true))
          return
        }
        if (!result.blob || !result.blob.size) { // nothing was recorded at all
          if (voiceTimedOut) await send(typedRequest('', true))
          return
        }
        // otherwise the recording is sent (I'm done, or timed out), marked gate_unheard: the gateway transcribes speech
        // only (faster-whisper makes up "You" for silence otherwise, KI-43), says nothing was heard after I'm done if
        // it was silence, and after a time out saves what it heard, or "(No answer before the time limit.)", and moves on
      }
      const pending = keepPending(result.blob, { timedOut: voiceTimedOut, gateUnheard: !result.spoke })
      await send(audioRequest(pending), { pending })
    } catch (e) {
      micOn.value = false
      recorderOn.value = false
      micFailed.value = true
      error.value = 'The microphone is not available. Allow microphone access, or type your answer.'
    } finally {
      voiceRun = null
      maybeListen() // a nothing-heard reply or a failed send hands the turn back: listen again
    }
  })()
}

async function finishHandsFree(timedOut = false) {
  const run = voiceRun
  if (!run) return
  voiceTimedOut = timedOut === true
  voice.finishNow()
  await run
}

function retryMicrophone() {
  micFailed.value = false
  error.value = ''
  maybeListen()
}

watch([phase, canAnswer], () => {
  // the examiner is speaking, the answer is being sent, the exam paused or ended: the microphone closes
  if (handsFree.value && !['listening', 'recording'].includes(phase.value)) { voice.cancel(); micOn.value = false }
  maybeListen()
})
</script>

<style scoped>
.student-fields { display: grid; gap: 16px; margin: 20px 0; }
.recording-banner { grid-column: 1 / -1; margin: 0; padding: 12px; border: 1px solid var(--sf-line); background: var(--sf-note-bg); }
.privacy-actions { display: flex; flex-wrap: wrap; gap: 12px; margin: 20px 0; }
.privacy-document { padding: 20px; border: 1px solid var(--sf-text-3); margin-bottom: 20px; }
.privacy-text { white-space: pre-wrap; line-height: 1.65; }
.confirm-start { margin: 24px 0; line-height: 1.65; }
.student { max-width: 1640px; margin: 0 auto; }
.demo-banner { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-xs) var(--sf-space-md); margin: 0 0 var(--sf-space-md); padding: var(--sf-space-sm) var(--sf-space-md); border-left: var(--sf-rule-heavy) solid var(--sf-gold); background: var(--sf-note-bg); color: var(--sf-text); }
.demo-banner strong { font-size: var(--sf-fs-ui); }
.demo-banner span { flex: 1 1 260px; min-width: 0; font-size: var(--sf-fs-sm); }
/* hands-free exams: a video call. One column, the examiner large, a slim control bar underneath */
.live.call { grid-template-columns: minmax(0, 1fr); max-width: 1180px; margin: 0 auto; }
.call-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; padding: 12px 16px; }
.call-spacer { flex: 1 1 auto; }
.call-meta { color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-variant-numeric: tabular-nums; }
.call-meta.low { color: var(--sf-brick); font-weight: 700; }
.call-mic { display: inline-flex; align-items: center; gap: 8px; font-weight: 700; color: var(--sf-text-3); }
.call-mic svg { width: 34px; height: 34px; padding: 6px; border-radius: 50%; border: 2px solid currentColor; fill: currentColor;
  transform: scale(var(--level, 1)); transition: transform 90ms linear, color 150ms; }
.call-mic.open { color: var(--sf-gold); }
.call-mic.talking { color: var(--sf-purple); }
.call-mic.talking svg { box-shadow: 0 0 0 5px color-mix(in srgb, var(--sf-purple) 20%, transparent); }
.call-heard { margin: 0; justify-self: center; max-width: 70ch; text-align: center; color: var(--sf-text-2); }
.call-heard span { font-weight: 700; margin-right: 8px; color: var(--sf-text-3); text-transform: uppercase; font-size: var(--sf-fs-label); letter-spacing: 0.08em; }
.call-typed { display: flex; gap: 10px; align-items: flex-end; }
.call-typed textarea { flex: 1; }
.call-note { margin: 0; padding: 10px 12px; background: var(--sf-note-bg); }
@media (prefers-reduced-motion: reduce) { .call-mic svg { transition: none; transform: none; } }

/* Before the session: one stone block, set like a printed notice */
.intro { max-width: 680px; margin: var(--sf-space-xl) auto 0; padding: var(--sf-space-2xl) var(--sf-space-2xl) var(--sf-space-xl); animation: sf-rise var(--sf-dur-slow) var(--sf-ease-out); }
.intro-top { display: flex; gap: var(--sf-space-lg); align-items: flex-end; margin-bottom: var(--sf-space-lg); padding-bottom: var(--sf-space-lg); border-bottom: var(--sf-rule) solid var(--sf-line); }
.intro-top > div { min-width: 0; }
.intro-avatar { width: 88px; flex: none; aspect-ratio: 3 / 4; object-fit: cover; border-radius: var(--sf-radius-sm); border: var(--sf-rule) solid var(--sf-line-strong); background: var(--sf-stage); }
.intro h1 { margin: 0; }
.lede { margin: 0 0 var(--sf-space-md); color: var(--sf-text-2); font-size: var(--sf-fs-lead); line-height: 1.6; max-width: 60ch; }
.mode-note { margin: 0 0 var(--sf-space-md); padding: var(--sf-space-xs) var(--sf-space-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); border-radius: var(--sf-radius-sm); }
.facts { list-style: none; margin: 0 0 var(--sf-space-lg); padding: 0; color: var(--sf-text-2); border-top: var(--sf-rule) solid var(--sf-line); }
.facts li { position: relative; padding: var(--sf-space-xs) 0 var(--sf-space-xs) var(--sf-space-lg); border-bottom: var(--sf-rule) solid var(--sf-line); }
.facts li::before { content: ""; position: absolute; left: 2px; top: calc(var(--sf-space-xs) + 0.62em); width: 7px; height: 7px; background: var(--sf-gold); }
.name { margin-bottom: var(--sf-space-md); }
.identity { display: flex; gap: var(--sf-space-sm); align-items: center; flex-wrap: wrap; padding: var(--sf-space-sm) var(--sf-space-md); margin: 0 0 var(--sf-space-md); border-radius: var(--sf-radius-sm); border: var(--sf-rule) dashed var(--sf-note-line); background: var(--sf-note-bg); color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.identity > span:last-child { flex: 1 1 240px; min-width: 0; }
.fine-left { margin: 0 0 var(--sf-space-md); color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
.consent { display: flex; gap: var(--sf-space-sm); align-items: flex-start; font-weight: 600; cursor: pointer; }
.consent input { width: 18px; height: 18px; margin-top: 3px; flex: none; accent-color: var(--sf-accent); }
.fine { margin: var(--sf-space-xs) 0 var(--sf-space-lg) 30px; color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
.intro-actions { display: flex; justify-content: flex-end; gap: var(--sf-space-sm); padding-top: var(--sf-space-lg); border-top: var(--sf-rule) solid var(--sf-line); }
/* the intro form is one fieldset so a failed load can disable all of it; it draws nothing itself */
.intro-form { border: 0; margin: 0; padding: 0; min-width: 0; }
.setup-failed { margin: 0 0 var(--sf-space-lg); padding: var(--sf-space-sm) var(--sf-space-md); border-left: 3px solid var(--sf-brick); background: var(--sf-note-bg); color: var(--sf-text); font-weight: 600; }
.setup-failed p { margin: 0 0 var(--sf-space-xs); }
.missing { margin: var(--sf-space-sm) 0 0; color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.missing p { margin: 0; font-weight: 600; }
.missing ul { margin: var(--sf-space-2xs) 0 0; padding-left: var(--sf-space-lg); }
.alt-line { margin: 0 0 var(--sf-space-md); }
.unlock-hint { margin-bottom: var(--sf-space-xs); }
.big { min-height: 48px; padding: 0 var(--sf-space-xl); font-size: var(--sf-fs-body); letter-spacing: 0.02em; }
.sample-note { margin: var(--sf-space-md) 0 0; color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
/* synthetic persona disclosure: a small boxed line, readable in both themes */
.disclosure { display: inline-block; margin: var(--sf-space-xs) 0 0; padding: 2px var(--sf-space-sm); border: var(--sf-rule) solid var(--sf-note-line); border-radius: var(--sf-radius-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); font-weight: 600; }
.stage-disclosure { justify-self: center; margin: calc(-1 * var(--sf-space-xs)) 0 0; text-align: center; }
.resume-note { padding: var(--sf-space-sm) var(--sf-space-md); border-left: 3px solid var(--sf-gold); background: var(--sf-note-bg); color: var(--sf-text); }
.time-left { font-variant-numeric: tabular-nums; color: var(--sf-accent-text); }
.time-left.low { color: var(--sf-brick); }
/* time limit per answer */
.answer-timer { padding-bottom: var(--sf-space-md); border-bottom: var(--sf-rule) solid var(--sf-line); }
.answer-timer-num { font-size: var(--sf-fs-lead); font-variant-numeric: tabular-nums; }
.answer-timer .bar i { background: var(--sf-gold); transition: width 0.2s linear; }
.answer-timer.low .answer-timer-num { color: var(--sf-brick); }
.answer-timer.low .bar i { background: var(--sf-brick); }
.answer-timer.paused { color: var(--sf-text-3); }
.review { display: grid; gap: var(--sf-space-sm); padding: var(--sf-space-md); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); border: var(--sf-rule) solid var(--sf-gold); }
.review h3 { margin: 0; }
.review .heard-text { margin: 0; }
.review-heard { padding: var(--sf-space-sm) var(--sf-space-md); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); border: var(--sf-rule) solid var(--sf-line); }
.review-audio { width: 100%; }
.review-actions { display: flex; flex-wrap: wrap; gap: var(--sf-space-sm); }
.review-note { margin: 0; }
.no-redo-note { color: var(--sf-note); }
.review-timer .bar i { background: var(--sf-gold); transition: width 0.2s linear; }
.review-timer.low .answer-timer-num { color: var(--sf-brick); }
.review-timer.low .bar i { background: var(--sf-brick); }
.answer-time-up { margin: 0; padding: var(--sf-space-xs) var(--sf-space-sm); border-radius: var(--sf-radius-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); }
.sf-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }

/* The exam: the examiner's stage on the left, the answer desk on the right */
.live { display: grid; grid-template-columns: minmax(0, 1fr) minmax(320px, 380px); gap: var(--sf-space-xl); align-items: start; animation: sf-rise var(--sf-dur-slow) var(--sf-ease-out); }
.stage { display: grid; gap: var(--sf-space-md); min-width: 0; container-type: inline-size;
  /* the examiner's picture takes the height the window has left once the banner, the question text and the
     controls are counted, so the question and the controls are on screen without scrolling (2026-11-11) */
  --stage-h: clamp(260px, calc(100vh - 440px), 70vh); }
/* hands-free: the call bar sits under the question, so the picture gives up a little more */
.live.call .stage { --stage-h: clamp(260px, calc(100vh - 500px), 70vh); }
/* Index cards: the card and the table fill the frame, but their text is sized from this column's width (cqw), so a
   shorter frame leaves a card with room for only a few lines. A stage that holds cards keeps the full 70vh. */
.live .stage.cards { --stage-h: 70vh; }
.frame {
  position: relative;
  /* As wide as the column allows: up to 16:9 like a video call, never narrower than 4:3 (75cqw = three
     quarters of the stage column's width); the height is --stage-h, at most the old 70vh */
  height: min(var(--stage-h), 75cqw);
  margin: 0 auto;
  width: 100%;
  max-width: calc(var(--stage-h) * 16 / 9);
  border-radius: var(--sf-radius);
  overflow: hidden;
  background: var(--sf-stage);
  border: var(--sf-rule) solid var(--sf-line-strong);
  outline: 2px solid transparent;
  outline-offset: 3px;
  transition: outline-color var(--sf-dur) var(--sf-ease-out), border-color var(--sf-dur) var(--sf-ease-out);
}
.frame video { width: 100%; height: 100%; object-fit: cover; display: block; }
/* The live examiner is never a still picture (2026-11-10). His own loop moves only a few pixels, so between lines he
   looked frozen. The whole picture now moves the way a person keeps still: a slow sway about the bottom edge (his
   seat), breathing and a little drift, each on its own period so the motion does not visibly repeat. He also changes
   posture with the turn: he leans in and dips his head a little every few seconds while the student answers
   (is-listen, on a fixed timer, never tied to what the student says), tilts his head while the next line is
   prepared (is-think) and sits up to speak (is-talk).
   The numbers are bounded (studentFlow.test.js checks them) so the picture always fills its 3:4 box and the
   "AI-generated persona" line drawn on the frame stays readable: a scale s leaves (s - 1) / 2 of the width on each
   side, which has to cover 4/3 of the total tilt in radians (sway plus posture) plus the sideways drift, and the
   0.5% push down covers the bottom corners the tilt lifts. Every posture keeps the same list of transform functions,
   so one posture turns into the next smoothly. */
.live-video { position: relative; width: 100%; height: 100%; overflow: hidden; }
/* The nod runs in every state and only its strength (--nod-amp) changes, so leaving Listening eases the head
   back instead of deleting the animation mid-nod, which made it jump (owner, 2026-11-11). */
@property --nod-amp { syntax: '<percentage>'; inherits: false; initial-value: 0%; }
.live-pose { --nod-amp: 0%; width: 100%; height: 100%; transform-origin: 50% 100%; transform: translateY(0.5%) scale(1.04) rotate(0deg); transition: transform 1100ms var(--sf-ease-in-out), --nod-amp 900ms var(--sf-ease-in-out); animation: live-nod 7.3s var(--sf-ease-in-out) 2.4s infinite; }
.live-video.is-listen .live-pose { --nod-amp: 0.5%; transform: translateY(0.5%) scale(1.05) rotate(-0.3deg); }
.live-video.is-think .live-pose { transform: translateY(0.5%) scale(1.04) rotate(0.3deg); }
.live-video.is-talk .live-pose { transform: translateY(0.5%) scale(1.045) rotate(0deg); }
.live-pose video { transform-origin: 50% 100%; animation: live-sway 5.3s var(--sf-ease-in-out) infinite alternate, live-breathe 2.3s ease-in-out infinite alternate, live-drift 7.9s ease-in-out infinite alternate; }
@keyframes live-sway { from { rotate: -0.4deg; } to { rotate: 0.4deg; } }
@keyframes live-breathe { from { scale: 1; } to { scale: 1.006; } }
@keyframes live-drift { from { translate: -0.3% 0; } to { translate: 0.3% 0.25%; } }
@keyframes live-nod { 0%, 15%, 100% { translate: 0 0; } 6% { translate: 0 var(--nod-amp); } }
@media (prefers-reduced-motion: reduce) { .live-pose, .live-pose video { animation: none; transition: none; } }
.frame.speaking { border-color: var(--sf-speaking); outline-color: var(--sf-speaking); }
.frame.listening { border-color: var(--sf-gold); outline-color: var(--sf-gold); }
.frame-wait { position: absolute; inset: 0; display: grid; place-items: center; color: var(--sf-text-2); font-weight: 600; background: var(--sf-stage); }
/* Animated-image avatars: gentle breathing while idle, a lift and voice bars while speaking */
.still { width: 100%; height: 100%; object-fit: cover; display: block; transform-origin: 50% 80%; animation: breathe 5.5s var(--sf-ease-in-out) infinite; }
.frame.static.speaking .still { animation: talk 0.9s var(--sf-ease-in-out) infinite; }
@keyframes breathe { 0%, 100% { transform: scale(1); } 50% { transform: scale(1.012) translateY(-2px); } }
@keyframes talk { 0%, 100% { transform: scale(1.008) translateY(-1px); } 50% { transform: scale(1.02) translateY(-4px); } }
.voice-bars { position: absolute; left: 50%; bottom: var(--sf-space-md); transform: translateX(-50%); display: flex; gap: 5px; align-items: flex-end; height: 34px; padding: 6px var(--sf-space-sm); border-radius: var(--sf-radius-sm); border: var(--sf-rule) solid var(--sf-line); background: var(--sf-surface); opacity: 0; transition: opacity var(--sf-dur) var(--sf-ease-out); }
.frame.static.speaking .voice-bars { opacity: 1; }
.voice-bars i { width: 5px; height: 22px; background: var(--sf-accent); transform-origin: 50% 100%; transform: scaleY(0.3); animation: bar 0.8s var(--sf-ease-in-out) infinite; }
.voice-bars i:nth-child(2) { animation-delay: 0.1s; }
.voice-bars i:nth-child(3) { animation-delay: 0.2s; }
.voice-bars i:nth-child(4) { animation-delay: 0.3s; }
.voice-bars i:nth-child(5) { animation-delay: 0.4s; }
@keyframes bar { 0%, 100% { transform: scaleY(0.27); } 50% { transform: scaleY(1); } }
.frame-state {
  position: absolute;
  left: var(--sf-space-sm);
  top: var(--sf-space-sm);
  padding: 3px var(--sf-space-sm);
  border-radius: var(--sf-radius-sm);
  background: var(--sf-surface);
  color: var(--sf-text);
  font-size: var(--sf-fs-label);
  font-weight: 650;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  border: var(--sf-rule) solid var(--sf-line-strong);
  transition: background-color var(--sf-dur) var(--sf-ease-out), color var(--sf-dur) var(--sf-ease-out);
}
.frame.speaking .frame-state { background: var(--sf-purple); border-color: var(--sf-purple); color: var(--sf-ink-on-purple); }
.frame.listening .frame-state { background: var(--sf-gold); border-color: var(--sf-gold); color: var(--sf-ink-on-gold); }
/* the question itself is set in the serif, the way it would read on a printed exam */
.caption { max-width: max(calc(var(--stage-h) * 16 / 9), 640px); margin: 0 auto; width: 100%; padding: var(--sf-space-md) var(--sf-space-lg) var(--sf-space-lg); border-radius: var(--sf-radius); background: var(--sf-surface); border: var(--sf-rule) solid var(--sf-line); box-shadow: var(--sf-shadow); min-height: 96px; }
.caption-who { margin: 0 0 var(--sf-space-xs); color: var(--sf-accent-text); font-size: var(--sf-fs-label); font-weight: 700; letter-spacing: 0.14em; text-transform: uppercase; }
.caption-text { margin: 0; font-family: var(--sf-font-display); font-size: clamp(20px, 1.5vw, 30px); line-height: 1.5; overflow-wrap: anywhere; }

.panel { padding: var(--sf-space-lg); display: grid; gap: var(--sf-space-md); position: sticky; top: 88px; min-width: 0; }
.progress { padding-bottom: var(--sf-space-md); border-bottom: var(--sf-rule) solid var(--sf-line); }
.progress-row { display: flex; justify-content: space-between; gap: var(--sf-space-sm); font-weight: 650; font-size: var(--sf-fs-sm); margin-bottom: var(--sf-space-xs); font-variant-numeric: tabular-nums; }
.bar { height: 4px; background: var(--sf-track); overflow: hidden; }
.bar i { display: block; height: 100%; background: var(--sf-accent); transition: width var(--sf-dur-slow) var(--sf-ease-out); }
.status { margin: 0; font-size: var(--sf-fs-lead); font-weight: 600; min-height: 52px; }
/* Index cards: the student's display choices */
.display-options { display: grid; gap: var(--sf-space-2xs); margin: var(--sf-space-sm) 0 0; padding: var(--sf-space-sm) var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); }
.display-options legend { padding: 0 var(--sf-space-2xs); font-weight: 700; }
.display-options label { display: flex; gap: var(--sf-space-xs); align-items: center; cursor: pointer; }
.display-options input { width: 18px; height: 18px; accent-color: var(--sf-accent); }
.display-options .fine-left { margin: 0; }

.status.listening, .status.recording { color: var(--sf-accent-text); }

/* Hold to answer: a large flat block, not a glowing orb */
.talk {
  position: relative;
  display: grid;
  place-items: center;
  align-content: center;
  gap: var(--sf-space-xs);
  width: 100%;
  min-height: 136px;
  border-radius: var(--sf-radius);
  border: var(--sf-rule) solid var(--sf-line-strong);
  background: var(--sf-surface-2);
  color: var(--sf-text-3);
  font: inherit;
  font-weight: 700;
  cursor: pointer;
  user-select: none;
  touch-action: none;
  transition: background-color var(--sf-dur) var(--sf-ease-out), color var(--sf-dur) var(--sf-ease-out), border-color var(--sf-dur) var(--sf-ease-out), transform 100ms var(--sf-ease-out);
}
.talk svg { width: 40px; height: 40px; fill: currentColor; }
.talk span { font-size: var(--sf-fs-ui); letter-spacing: 0.04em; }
.talk.ready { background: var(--sf-accent); border-color: var(--sf-accent); color: var(--sf-accent-ink); }
.talk.ready:hover { background: var(--sf-accent-hover); }
.talk.recording { background: var(--sf-rec-bg); border-color: var(--sf-rec-bg); color: var(--sf-rec-ink); transform: translateY(1px); }
/* while recording, a hairline frame breathes outward: transform and opacity only */
.talk::after { content: ""; position: absolute; inset: -5px; border: 2px solid var(--sf-rec-bg); border-radius: var(--sf-radius); opacity: 0; pointer-events: none; }
.talk.recording::after { animation: rec 1.2s var(--sf-ease-out) infinite; }
@keyframes rec { 0% { opacity: 0.9; transform: scale(0.98); } 100% { opacity: 0; transform: scale(1.04); } }
.talk:disabled { cursor: not-allowed; }
/* waiting: three dots that take turns, so a wait never looks like a frozen page */
.wait-dots { display: inline-flex; gap: 4px; margin-left: 8px; vertical-align: middle; }
.wait-dots i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; opacity: 0.25; animation: wait-dot 1.2s ease-in-out infinite; }
.wait-dots i:nth-child(2) { animation-delay: 0.2s; }
.wait-dots i:nth-child(3) { animation-delay: 0.4s; }
@keyframes wait-dot { 0%, 80%, 100% { opacity: 0.25; } 40% { opacity: 1; } }
@media (prefers-reduced-motion: reduce) { .wait-dots i { animation: none; opacity: 0.7; } }
.hint { margin: calc(-1 * var(--sf-space-xs)) 0 0; text-align: center; color: var(--sf-text-3); font-size: var(--sf-fs-sm); }
.send-hint { margin: var(--sf-space-xs) 0 0; text-align: left; }
.heard { padding: var(--sf-space-sm) var(--sf-space-md); border-radius: var(--sf-radius-sm); background: var(--sf-surface-2); border: var(--sf-rule) solid var(--sf-line); }
.heard-label { margin: 0 0 var(--sf-space-2xs); color: var(--sf-text-3); font-size: var(--sf-fs-label); font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase; }
.heard-text { margin: 0; color: var(--sf-text-2); overflow-wrap: anywhere; }
.heard-note { margin: var(--sf-space-xs) 0 0; padding: var(--sf-space-xs) var(--sf-space-sm); border-radius: var(--sf-radius-sm); background: var(--sf-note-bg); color: var(--sf-note); font-size: var(--sf-fs-sm); font-weight: 600; }
/* demo mode: a lip-sync avatar is shown as its still, and says so */
.demo-still-note { margin: calc(-1 * var(--sf-space-xs)) auto 0; width: 100%; max-width: calc(70vh * 0.75); color: var(--sf-text-2); font-size: var(--sf-fs-sm); font-weight: 600; text-align: center; }
.typed { border-top: var(--sf-rule) solid var(--sf-line); padding-top: var(--sf-space-sm); }
.typed summary { cursor: pointer; color: var(--sf-text-2); font-weight: 600; font-size: var(--sf-fs-ui); }
.typed summary:hover { color: var(--sf-accent-text); }
.typed textarea { margin: var(--sf-space-sm) 0 var(--sf-space-xs); }
.actions { display: flex; flex-wrap: wrap; gap: var(--sf-space-xs); padding-top: var(--sf-space-sm); border-top: var(--sf-rule) solid var(--sf-line); }
.end-confirm { display: inline-flex; flex-wrap: wrap; align-items: center; gap: var(--sf-space-xs); font-weight: 600; }
.choose-exam .sf-field { margin: var(--sf-space-md) 0; }
.exam-options { margin: 0 0 var(--sf-space-lg); padding: 0; border: 0; display: grid; gap: var(--sf-space-xs); }
.exam-options legend { padding: 0; margin-bottom: var(--sf-space-xs); font-weight: 700; }
.exam-option { display: flex; gap: var(--sf-space-sm); align-items: flex-start; padding: var(--sf-space-sm) var(--sf-space-md); border: var(--sf-rule) solid var(--sf-line); border-radius: var(--sf-radius-sm); cursor: pointer; }
.exam-option.picked { border-color: var(--sf-accent-text); background: var(--sf-surface-2); }
.exam-option input { margin-top: 4px; }
.exam-option strong { display: block; }
.exam-option small { display: block; color: var(--sf-text-2); font-size: var(--sf-fs-sm); }
.change-exam { margin: 0 0 var(--sf-space-sm); text-align: right; }
.link-btn { padding: 0; border: 0; background: none; color: var(--sf-accent-text); font: inherit; font-size: var(--sf-fs-sm); text-decoration: underline; cursor: pointer; }
.link-btn:hover { color: var(--sf-text); }
.done h2 { margin: 0 0 var(--sf-space-xs); }
.done p { margin: 0 0 var(--sf-space-md); color: var(--sf-text-2); }
.error { margin: 0; color: var(--sf-brick); font-weight: 600; }
@media (max-width: 900px) {
  .live { grid-template-columns: minmax(0, 1fr); }
  .panel { position: static; }
}
@media (max-width: 600px) {
  .intro { margin-top: var(--sf-space-xs); padding: var(--sf-space-lg) var(--sf-space-md); }
  .intro-top { gap: var(--sf-space-md); }
  .intro-avatar { width: 64px; }
  .panel { padding: var(--sf-space-md); }
  .caption { padding: var(--sf-space-sm) var(--sf-space-md) var(--sf-space-md); }
}

.intro { max-width: 880px; padding: 40px; border-top: 5px solid var(--sf-purple); }
.intro-top { align-items: center; background: var(--sf-note-bg); margin: -40px -40px 28px; padding: 28px 40px; border-bottom: 3px solid var(--sf-gold); }
.student-fields { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 12px; }
.student-fields > label:last-child { grid-column: 1 / -1; max-width: 360px; }
.sf-section-title { margin-top: 28px; padding-top: 16px; border-top: 1px solid var(--sf-line); font-size: 18px; }
.lede, .facts { color: var(--sf-text); }
.intro-actions { margin-top: 20px; }
@media (max-width: 650px) { .intro { padding: 24px; } .intro-top { margin: -24px -24px 20px; padding: 24px; } .student-fields { grid-template-columns: 1fr; } .student-fields > label:last-child { max-width: none; } }
</style>
