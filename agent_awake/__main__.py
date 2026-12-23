import sys

if __package__:
    from agent_awake.cli import main
else:  # run as `python <directory>`: the installed copy's hooks start this way
    import os

    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from agent_awake.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
