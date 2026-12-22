/** Windows 客户端不收网址，只收“接口名 + 参数”。这里把页面平常写的路径换成接口名，清单由主进程给。 */
export type Named = { op: string; kind: string; path: Record<string, string>; query: Record<string, string> }

type Rule = { op: string; kind: string; method: string; test: RegExp; names: string[] }

/** list 每条是“种类 方法 路径模板”。同时对得上几条时，写死的字多的优先，例如 /home/reminders 不能当成 /home/{ref} */
export function matcher(list: string[]) {
  const rules: Rule[] = list.map((line) => {
    const [kind, method, template] = line.split(' ')
    const names = [...template.matchAll(/\{(\w+)\}/g)].map((m) => m[1])
    const test = new RegExp('^' + template.replace(/[.*+?^$()|[\]\\]/g, '\\$&').replace(/\{\w+\}/g, '([^/]+)') + '$')
    return { op: method + ' ' + template, kind, method, test, names }
  }).sort((a, b) => a.names.length - b.names.length)
  return (method: string, url: string): Named | null => {
    const [path, search = ''] = url.split('?')
    for (const r of rules) {
      const m = r.method === method && r.test.exec(path)
      if (m) return { op: r.op, kind: r.kind, path: Object.fromEntries(r.names.map((n, i) => [n, decodeURIComponent(m[i + 1])])), query: Object.fromEntries(new URLSearchParams(search)) }
    }
    return null
  }
}
