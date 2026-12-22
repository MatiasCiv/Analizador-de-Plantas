import threading
from pycomm3 import LogixDriver


# ===================================================
# OBJETO DE COMUNICACIONES PLC (COMM) - PYCOMM3
# ===================================================
class CommPLC:
    def __init__(self, ip, slot=0, timeout=1.0):
        self.ip = ip
        self.slot = slot
        self.timeout = timeout
        self.plc = None
        self.lock = threading.Lock()
        self.connected = False

    @property
    def _path(self):
        # CompactLogix 5069 suele usar slot 0 (solo IP); si slot > 0 usa ruta CIP estándar
        return f"{self.ip}/{self.slot}" if self.slot else self.ip

    def connect(self):
        try:
            # init_tags=False evita descargar los 40 MB de símbolos del controlador al conectar
            self.plc = LogixDriver(
                self._path,
                init_tags=False,
                init_program_tags=False,
                socket_timeout=self.timeout,
            )
            self.plc.open()
            self.connected = True
            return True
        except Exception:
            self.plc = None
            self.connected = False
            return False

    def read(self, tag, count=1):
        """
        Lee un tag individual, un array (count > 1) o una lista de tags en bloque CIP.
        Devuelve el valor (o lista de valores) si la lectura es válida, o None si hay fallo.
        """
        with self.lock:
            if not self.connected or self.plc is None:
                if not self.connect():
                    return None
            try:
                # Caso 1: Lista o tupla de tags -> lectura múltiple empaquetada en 1 paquete CIP
                if isinstance(tag, (list, tuple)):
                    if not tag:
                        return []
                    results = self.plc.read(*tag)
                    if not isinstance(results, list):
                        results = [results]
                    return [r.value if r.error is None else None for r in results]

                # Caso 2: Tag único o array (ej. read("HEATMAP_DATA[0]", 50))
                query = f"{tag}{{{count}}}" if count and count > 1 else tag
                res = self.plc.read(query)
                if res.error is None:
                    return res.value
                return None

            except Exception:
                self._safe_close()
                return None

    def _safe_close(self):
        if self.plc:
            try:
                self.plc.close()
            except Exception:
                pass
        self.plc = None
        self.connected = False

    def close(self):
        with self.lock:
            self._safe_close()
