"""Seat priority scoring and contiguous seat selection logic."""

from typing import Optional


def get_seat_priority(row: str, col_str: str, priority_seats: Optional[list[str]] = None) -> Optional[str]:
    """Return a priority label if the seat matches custom selection or the default matrix."""
    if not row or not col_str:
        return None
    seat_id = f"{str(row).upper()}{col_str}"
    if priority_seats:
        if seat_id in priority_seats:
            return f"User Selection ({seat_id})"
        return None
    try:
        col = int(col_str)
    except ValueError:
        return None
    row = row.upper()
    if not (20 <= col <= 30):
        return None
    valid_rows = {"G", "H", "I", "J", "K", "L", "M", "N"}
    if row not in valid_rows:
        return None
    if row == "K":
        return "P1 (Row K)"
    if row == "J":
        return "P2 (Row J)"
    if row == "L" and (col == 20 or col == 30):
        return "P2 (Seat L20/L30)"
    if row in {"M", "N", "H", "G"}:
        return f"P3 (Row {row})"
    return "P4 (General Matrix)"


def find_target_seats(
    seat_layout: dict,
    priority_seats: Optional[list[str]] = None,
    tickets_count: int = 2,
    adjacent: bool = True,
) -> Optional[list[str]]:
    """Find available priority seats matching ticket count and adjacency constraints."""
    available_seats = []
    for seat_id, val in seat_layout.items():
        status, row, num_str = val[0], val[1], val[2]

        is_priority = False
        if priority_seats:
            if seat_id in priority_seats:
                is_priority = True
        else:
            try:
                num = int(num_str)
                if row in ("G", "H", "I", "J", "K", "L", "M", "N") and 20 <= num <= 30:
                    is_priority = True
            except ValueError:
                pass

        if status == "1" and is_priority:
            available_seats.append(seat_id)

    if len(available_seats) < tickets_count:
        return None

    if not adjacent:
        return available_seats[:tickets_count]

    rows: dict[str, list[tuple[int, str]]] = {}
    for seat_id in available_seats:
        val = seat_layout[seat_id]
        row, num_str = val[1], val[2]
        try:
            num = int(num_str)
            rows.setdefault(row, []).append((num, seat_id))
        except ValueError:
            continue

    valid_sequences = []
    for _row, seats_info in rows.items():
        sorted_seats = sorted(seats_info, key=lambda x: x[0])
        for i in range(len(sorted_seats) - tickets_count + 1):
            subseq = sorted_seats[i : i + tickets_count]
            if all(subseq[j + 1][0] - subseq[j][0] == 1 for j in range(tickets_count - 1)):
                valid_sequences.append([s[1] for s in subseq])

    return valid_sequences[0] if valid_sequences else None


def find_any_contiguous_pair(seat_layout: dict) -> Optional[list[str]]:
    """Find any two adjacent available seats (used by --test-mode)."""
    rows: dict[str, list[int]] = {}
    for _seat_id, val in seat_layout.items():
        status, row, num_str = val[0], val[1], val[2]
        try:
            num = int(num_str)
        except ValueError:
            continue
        if status == "1":
            rows.setdefault(row, []).append(num)

    for row, nums in sorted(rows.items()):
        unique_nums = sorted(set(nums))
        for i in range(len(unique_nums) - 1):
            if unique_nums[i + 1] - unique_nums[i] == 1:
                return [f"{row}{unique_nums[i]}", f"{row}{unique_nums[i + 1]}"]
    return None

