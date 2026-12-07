import { OdinApp } from "@dssg/odin-react";

import { OdinSequencerAgent } from "../lib";
import "./app.css";

/** The standalone app served by the agent: the chat, under the ODIN navigation bar. */
const App = () => (
  <OdinApp title="Sequencer Agent">
    <div className="agent-app-page">
      <OdinSequencerAgent />
    </div>
  </OdinApp>
);

export default App;
