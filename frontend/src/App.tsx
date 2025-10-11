import { useContext } from "react";
import { ConfigContext } from "./contexts/ConfigContext";
import { UserContext } from "./contexts/UserContext";
import ChatBox from "./components/ChatBox/ChatBox";
import LoginForm from "./components/LoginForm/LoginForm";
import ChatWidget from "./components/Widget/ChatWidget";
import ChatEmbedded from "./components/Embedded/ChatEmbedded";
import PlaylistPanel from "./playlist/PlaylistPanel";


export default function App() {
  const { config } = useContext(ConfigContext);
  const { user } = useContext(UserContext);

  const content = !user && config.useLogin ? <LoginForm /> : <ChatBox />;
  return config.useWidget ? (
    <ChatWidget>
      <div style={{ display: "flex", height: "100%", justifyContent: "center"}}>
        <div >
          {content}
        </div>
        <PlaylistPanel />
      </div>
    </ChatWidget>
  ) : (
    <ChatEmbedded>
      <div style={{ display: "flex", height: "100%",  justifyContent: "center"  }}>
        <div >
          {content}
        </div>
        <PlaylistPanel />
      </div>
    </ChatEmbedded>
  );
}
