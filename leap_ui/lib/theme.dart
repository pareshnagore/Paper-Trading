import 'package:flutter/material.dart';

/// Shared brand colours and small widgets so every screen uses the same tags and status colours.
class Brand {
  Brand._();

  static const buy = Color(0xFF16A34A);
  static const sell = Color(0xFFDC2626);
  static const gtc = Color(0xFF2563EB);
  static const day = Color(0xFFD97706);
  static const warn = Color(0xFFEA580C);

  static const momentum = Color(0xFF7C3AED);
  static const value = Color(0xFF0D9488);
  static const swing = Color(0xFFEA580C);
  static const volume = Color(0xFF0284C7);

  static Color portfolio(String name) => switch (name) {
        'Momentum' => momentum,
        'Value' => value,
        'Swing' => swing,
        'Volume' => volume,
        _ => const Color(0xFF475569),
      };

  static Color status(String s) => switch (s) {
        'FILLED' => buy,
        'PARTIALLY_FILLED' => const Color(0xFF0D9488),
        'PENDING' => gtc,
        'WAITING_TRIGGER' => momentum,
        'CANCELLED' => const Color(0xFF64748B),
        'REJECTED' || 'EXPIRED' => sell,
        _ => const Color(0xFF64748B),
      };
}

/// Filled pill chip used for tags (portfolio, validity, status).
class TagChip extends StatelessWidget {
  const TagChip({super.key, required this.label, required this.color, this.icon});
  final String label;
  final Color color;
  final IconData? icon;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: color.withValues(alpha: 0.35)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (icon != null) ...[
            Icon(icon, size: 13, color: color),
            const SizedBox(width: 4),
          ],
          Text(label,
              style: TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w700)),
        ],
      ),
    );
  }
}

/// Status pill. Colour follows Brand.status; label is human text.
class StatusChip extends StatelessWidget {
  const StatusChip({super.key, required this.status});
  final String status;

  @override
  Widget build(BuildContext context) {
    return TagChip(label: statusLabel(status), color: Brand.status(status));
  }
}

String statusLabel(String s) => switch (s) {
      'PENDING' => 'Open',
      'PARTIALLY_FILLED' => 'Partly filled',
      'WAITING_TRIGGER' => 'Waiting trigger',
      'FILLED' => 'Filled',
      'CANCELLED' => 'Cancelled',
      'REJECTED' => 'Rejected',
      'EXPIRED' => 'Expired',
      _ => s.replaceAll('_', ' ').toLowerCase(),
    };

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/// dd MMM, HH:mm in local time, without the intl package.
String fmtDateTime(int ms) {
  final d = DateTime.fromMillisecondsSinceEpoch(ms);
  String two(int n) => n.toString().padLeft(2, '0');
  return '${two(d.day)} ${_months[d.month - 1]}, ${two(d.hour)}:${two(d.minute)}';
}

/// dd MMM yyyy in local time: a trade spans days, so the year is carried.
String fmtDate(int ms) {
  final d = DateTime.fromMillisecondsSinceEpoch(ms);
  return '${d.day.toString().padLeft(2, '0')} ${_months[d.month - 1]} ${d.year}';
}
