import api from '@/services/api'

// Descarga un archivo del backend con la sesión del usuario (el token va en
// el header, así que no sirve un <a href> directo). nombre es el respaldo
// si el navegador no puede leer Content-Disposition.
export async function descargarArchivo(url, params, nombre) {
  let data, headers
  try {
    ({ data, headers } = await api.get(url, { params, responseType: 'blob' }))
  } catch (e) {
    // Con responseType blob el detalle del error también llega como Blob.
    const blob = e.response?.data
    if (blob instanceof Blob) {
      try {
        const detalle = JSON.parse(await blob.text()).detail
        throw new Error(typeof detalle === 'string' ? detalle : 'No se pudo descargar el archivo')
      } catch (parseo) {
        if (parseo instanceof SyntaxError) throw new Error('No se pudo descargar el archivo')
        throw parseo
      }
    }
    throw new Error('No se pudo descargar el archivo')
  }
  const cabecera = headers?.['content-disposition'] || ''
  const enCabecera = /filename="?([^";]+)"?/.exec(cabecera)?.[1]
  const enlace = document.createElement('a')
  enlace.href = URL.createObjectURL(data)
  enlace.download = enCabecera || nombre
  document.body.appendChild(enlace)
  enlace.click()
  enlace.remove()
  setTimeout(() => URL.revokeObjectURL(enlace.href), 1000)
}
