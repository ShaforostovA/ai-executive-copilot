import { useState } from "react";
import "./meetings.css";
import { MeetingMinutesView } from "./MeetingMinutesView";
import { RecordingUploadForm } from "./RecordingUploadForm";
import { demoCapabilities, demoMinutes, demoRecording, demoTranscript } from "./mockData";
import type { RecordingDraft } from "./types";

/**
 * Isolated RC8 prototype on synthetic DEMO data. Not routed in App.tsx and does not call the
 * backend: the upload is only validated locally and then the DEMO minutes are shown.
 */
export function MeetingsPrototype() {
  const [submitted, setSubmitted] = useState<RecordingDraft | null>(null);
  return (
    <div className="dashboard-grid">
      <section className="integrations-panel">
        <div className="section-heading">
          <h1>Стенографист встреч</h1>
          <span className="badge badge-demo">DEMO</span>
        </div>
        <RecordingUploadForm capabilities={demoCapabilities} onSubmit={setSubmitted} />
        {submitted ? (
          <p className="muted" role="status">
            Прототип: файл «{submitted.file.name}» не отправлен, ниже показан DEMO-протокол.
          </p>
        ) : null}
      </section>
      <section className="integrations-panel">
        <MeetingMinutesView recording={demoRecording} transcript={demoTranscript} minutes={demoMinutes} />
      </section>
    </div>
  );
}
