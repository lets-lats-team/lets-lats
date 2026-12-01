"""작업을 실패로 끝낼 때 DB에 남길 오류 코드를 담는 예외."""


class JobError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
