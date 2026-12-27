# globals
hasError = False
errorMsg = ""
hasWarning = False
warningMsg = ""

# time globals
backup_start_time = 0
backup_end_time = 0
job_start_time = 0
job_end_time = 0

# backup file infos
backup_file = ""
backup_size = 0


def add_warning(message: str):
    """Keep both warnings if the container stop and the image refresh fail."""
    global hasWarning, warningMsg
    warningMsg = f"{warningMsg}\n{message}" if hasWarning else message
    hasWarning = True
