import './webBridge'; // first: the tablet copy's stand-in bridge (#7132), a no-op in the desk app
import './webBeacon'; // the tablet copy reports its status to Solace over Wi-Fi (#7132)
import './webTablet'; // tablet copy: one tab, screen on, full screen, USB-cable banner (#7132)
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './styles/global.css';
import { installErrorHandlers } from './errors/reportError';

installErrorHandlers();

const root = createRoot(document.getElementById('root')!);
root.render(<App />);
