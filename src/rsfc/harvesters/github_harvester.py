import requests
from datetime import datetime, timedelta, timezone
import urllib
import yaml
from rsfc.utils import constants
from rsfc.utils.exceptions import GithubRateLimitExceeded, RepositoryNotFoundError, UnsupportedRepositoryError

def _is_gitlab_instance(host, timeout=10):
    # Check if this is a gitlab instance
    try:
        resp = requests.get(f"https://{host}/api/v4/version", timeout=timeout)
        return resp.status_code in (200, 401)   # 401 = GitLab API but unauthorized
    except requests.RequestException:
        return False    

def detect_repo_type(repo_url):
    """Return the forge type for a repository URL.
    Raises ValueError when the forge cannot be determined.
    """
    host = urllib.parse.urlparse(repo_url).netloc.lower()
    if "github.com" in host:
        return constants.REPO_TYPES[0]                      # "GITHUB"
    if "gitlab" in host or _is_gitlab_instance(host):
        return constants.REPO_TYPES[1]                      # "GITLAB"
    raise UnsupportedRepositoryError(
        f"Unsupported or undetectable forge for host '{host}' "
        f"(only GitHub and GitLab, including self-hosted, are supported)."
    )

class GithubHarvester:
    
    def __init__(self, repo_url, branch, tag, token):
        self.repo_url =  repo_url
        self.token = token
        self.repo_type = self.get_repo_type()
        self.session = self.init_session()
        self.api_url = self.get_repo_api_url()
        self.repo_info = self.get_repo_info()
        self.repo_branch = branch or tag or self.repo_info.get("default_branch", "main")
        self.version = self.get_soft_version()
        self.cff = self.get_cff_file()
        self.codemeta = self.get_codemeta_file()
        self.commits = self.get_commits()
        self.issues = self.get_issues()
        self.bug_issues = self.get_bugs()
        self.tests = self.get_tests()
        
        
    def init_session(self):
        session = requests.Session()
        if self.token and self.repo_type == constants.REPO_TYPES[0]:
            session.headers.update({"Authorization": f"token {self.token}"})
        elif self.repo_type == "GITLAB":
            session.headers.update({"PRIVATE-TOKEN": self.token})
            
        return session
    
    
    def get_repo_api_url(self):
        parsed_url = urllib.parse.urlparse(self.repo_url)
        path_parts = parsed_url.path.strip("/").split("/")
        if len(path_parts) < 2:
            raise ValueError("Error when parsing repository API URL")

        owner, repo = path_parts[-2], path_parts[-1]

        if self.repo_type == constants.REPO_TYPES[0]:
            url = f"https://api.github.com/repos/{owner}/{repo}"
        elif self.repo_type == constants.REPO_TYPES[1]:
            project_path = parsed_url.path.strip("/")
            if project_path.endswith(".git"):
                project_path = project_path[:-4]
            if not project_path:
                raise ValueError("Error when parsing repository API URL")
            project_path = urllib.parse.quote(project_path, safe="")
            url = f"https://{parsed_url.netloc}/api/v4/projects/{project_path}"
        else:
            raise ValueError("URL not within supported types (Github and Gitlab)")

        return url
    
    
    def get_repo_type(self):
        return detect_repo_type(self.repo_url)
    
    def get_repo_info(self):
        """
        Fetch the repository's basic info. Always called (even with -b or -v)
        to make sure the repository exists before going any further.
        """
        try:
            return self.safe_request("GET", self.api_url).json()
        except requests.HTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status in (401, 403, 404):
                # GitHub and GitLab also return 404 for private repos when no token is given
                raise RepositoryNotFoundError(
                    f"Repository '{self.repo_url}' not found (HTTP {status}). "
                    "Check the URL, or pass a token with '-t' if it is private."
                ) from e
            raise
        except requests.ConnectionError as e:
            raise RepositoryNotFoundError(
                f"Could not connect to '{self.repo_url}'. Check your connection and the URL."
            ) from e
    
    
    def get_codemeta_file(self):
        req_url = self.api_url + '/contents/codemeta.json'
        
        try:
            if self.repo_type == "GITHUB":
                req_url = self.api_url + '/contents/codemeta.json'
                headers = {'Accept': 'application/vnd.github.v3.raw'}
                params = {'ref': self.repo_branch}
                response = self.safe_request("GET", req_url, headers=headers, params=params)
                return response.json()

            elif self.repo_type == "GITLAB":
                project_path_encoded = self.api_url.split("/projects/")[-1]
                req_url = f"{self.api_url}/repository/files/codemeta.json/raw"
                params = {'ref': self.repo_branch}
                response = self.safe_request("GET", req_url, params=params)
                return response.json()

            else:
                return None
            
        except requests.RequestException:
            return None
            
    def get_cff_file(self):

        try:
            if self.repo_type == "GITHUB":
                req_url = self.api_url + '/contents/CITATION.cff'
                headers = {'Accept': 'application/vnd.github.v3.raw'}
                params = {'ref': self.repo_branch}

                response = self.safe_request("GET", req_url, headers=headers, params=params)
                return yaml.safe_load(response.text)

            elif self.repo_type == "GITLAB":
                project_path_encoded = self.api_url.split("/projects/")[-1]
                req_url = f"{self.api_url}/repository/files/CITATION.cff/raw"
                params = {'ref': self.repo_branch}
                response = self.safe_request("GET", req_url, params=params)
                return yaml.safe_load(response.text)

            else:
                return None

        except requests.RequestException:
            return None
        
        
    def get_soft_version(self):
        try:
            releases_url = f"{self.api_url}/releases"

            response = self.safe_request("GET", releases_url)
            releases = response.json()

            latest_release = None
            latest_date = None

            for release in releases:
                if self.repo_type == "GITHUB":
                    date_str = release.get("published_at")
                    tag = release.get("tag_name")
                elif self.repo_type == "GITLAB":
                    date_str = release.get("released_at")
                    tag = release.get("tag_name")
                else:
                    raise ValueError("Unsupported repository type")

                if date_str and tag:
                    try:
                        dt = datetime.fromisoformat(date_str.rstrip("Z"))
                    except ValueError:
                        continue

                    if latest_release is None or dt > latest_date:
                        latest_release = tag
                        latest_date = dt

            return latest_release

        except Exception as e:
            print(f"Error fetching releases from {self.repo_type} at {releases_url}: {e}")
            return None
        
        
    def get_commits(self):
        since = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        commits_url = ""

        if self.repo_type == "GITHUB":
            commits_url = f"{self.api_url}/commits?sha={self.repo_branch}&since={since}&per_page=100"
            headers = {'Accept': 'application/vnd.github.v3.raw'}
            response = self.safe_request("GET", commits_url, headers=headers)

        elif self.repo_type == "GITLAB":
            commits_url = f"{self.api_url}/repository/commits?ref_name={self.repo_branch}&since={since}&per_page=100"
            response = self.safe_request("GET", commits_url)

        else:
            raise ValueError(f"Not supported repository: {self.repo_type}")

        if response.status_code == 200:
            commits = response.json()
        else:
            print(f"Error getting commits: {response.status_code}")
            commits = []

        return commits_url, commits

    
    
    def get_issues(self):
        since = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()

        if self.repo_type == "GITHUB":
            issues_url = f"{self.api_url}/issues?state=all&since={since}&per_page=100"
            headers = {'Accept': 'application/vnd.github.v3.raw'}
            response = self.safe_request("GET", issues_url, headers=headers)

        elif self.repo_type == "GITLAB":
            issues_url = f"{self.api_url}/issues?state=all&updated_after={since}&per_page=100"
            response = self.safe_request("GET", issues_url)

        else:
            raise ValueError(f"Not supported repository: {self.repo_type}")

        issues = []

        if response.status_code == 200:
            data = response.json()
            if self.repo_type == "GITHUB":
                issues = [issue for issue in data if "pull_request" not in issue]
            else:
                issues = data
        else:
            print(f"Error getting issues: {response.status_code}")

        return issues
    
    def get_bugs(self):

        if self.repo_type == "GITHUB":
            issues_url = f"{self.api_url}/issues?state=all&labels=bug&per_page=100"
            headers = {'Accept': 'application/vnd.github.v3+json'}
            response = self.safe_request("GET", issues_url, headers=headers)

        elif self.repo_type == "GITLAB":
            issues_url = f"{self.api_url}/issues?labels=bug&per_page=100"
            response = self.safe_request("GET", issues_url)

        else:
            raise ValueError(f"Not supported repository: {self.repo_type}")

        if response.status_code == 200:
            bugs = response.json()

            if self.repo_type == "GITHUB":
                bugs = [issue for issue in bugs if "pull_request" not in issue]

        else:
            print(f"Error getting bugs: {response.status_code}")
            bugs = []

        return bugs
        

    
    def get_tests(self):
        test_evidences = []

        if self.repo_type == "GITHUB":
            tree_url = f"{self.api_url}/git/trees/{self.repo_branch}?recursive=1"
            resp = self.safe_request("GET", tree_url, headers={'Accept': 'application/vnd.github.v3+json'})
            if resp.status_code == 200:
                test_evidences = resp.json().get("tree", [])

        elif self.repo_type == "GITLAB":
            tree_url = f"{self.api_url}/repository/tree?recursive=true&ref={self.repo_branch}&per_page=100"
            resp = self.safe_request("GET", tree_url)
            if resp.status_code == 200:
                test_evidences = [{"path": item["path"]} for item in resp.json()]

        else:
            raise ValueError("Unsupported repository type")

        return test_evidences
    
    
    #Funcion wrapper que implementa la captura de fallo por rate limit alcanzado en la API de Github/lab
    def safe_request(self, method, url, **kwargs):
        response = self.session.request(method, url, **kwargs)

        if self.repo_type == constants.REPO_TYPES[0] and response.status_code in (403, 429):
            remaining = response.headers.get("X-RateLimit-Remaining")
            if remaining == "0":
                reset = response.headers.get("X-RateLimit-Reset")
                if reset:
                    reset_time = datetime.fromtimestamp(int(reset))
                    raise GithubRateLimitExceeded(
                        f"GitHub rate limit exceeded. Resets at {reset_time}."
                    )
                else:
                    raise GithubRateLimitExceeded(
                        "GitHub rate limit exceeded."
                    )

        if self.repo_type == constants.REPO_TYPES[1] and response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            reset = response.headers.get("RateLimit-Reset")

            if retry_after:
                raise GithubRateLimitExceeded(
                    f"GitLab rate limit exceeded. Retry after {retry_after} seconds."
                )
            elif reset:
                reset_time = datetime.fromtimestamp(int(reset))
                raise GithubRateLimitExceeded(
                    f"GitLab rate limit exceeded. Resets at {reset_time}."
                )
            else:
                raise GithubRateLimitExceeded(
                    "GitLab rate limit exceeded."
                )

        response.raise_for_status()
        return response
