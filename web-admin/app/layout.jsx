import localFont from 'next/font/local';
import './globals.css';

const inter = localFont({src: './fonts/inter-variable.woff2', weight: '100 900', variable: '--font-inter', display: 'swap'});

export const metadata = {title: 'Supervisor Administration'};

export default function Layout({children}) {
  return <html lang="vi" className={inter.variable}><body>{children}</body></html>;
}
