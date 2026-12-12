export async function callAdmin(path, data, {quiet = false} = {}) {
  const response = await fetch('/api/admin/' + path, {
    method: data === undefined ? 'GET' : 'POST',
    headers: data === undefined ? {} : {'Content-Type': 'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data),
    cache: 'no-store',
  });
  if (response.ok) return response.json();
  if (response.status === 401 && quiet) return null;
  if (response.status === 429) {
    const retry = response.headers.get('Retry-After');
    throw Error(retry ? 'Quá nhiều lần đăng nhập. Thử lại sau ' + retry + ' giây.' : 'Vui lòng thử đăng nhập lại sau.');
  }
  if (response.status === 401) throw Error(path === 'login' ? 'Đăng nhập thất bại.' : 'Phiên đã hết hạn. Vui lòng đăng nhập lại.');
  const failure = await response.json().catch(() => null);
  throw Error(failure?.error || 'Yêu cầu thất bại (' + response.status + ').');
}
