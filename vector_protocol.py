"""Compatibility import; the implementation ships in the native component."""
from custom_components.vakio_vector.vector_protocol import MAX_PACKET_BYTES, Field, PacketError, Value, VectorState, decode_packet

__all__ = ["MAX_PACKET_BYTES","Field","PacketError","Value","VectorState","decode_packet"]
