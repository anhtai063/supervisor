import AdminShell from '../_modules/session/admin-shell';

export default function AdminLayout({children}) {
  return <AdminShell>{children}</AdminShell>;
}
