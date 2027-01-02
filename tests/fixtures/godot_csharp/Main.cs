using Godot;

// Red background; a mouse click turns it green and prints CLICK (x, y).
public partial class Main : Node2D
{
    private Color _color = Colors.Red;

    public override void _Ready() => GD.Print("C# ready on .NET ", System.Environment.Version);

    public override void _Draw()
    {
        DrawRect(new Rect2(0, 0, 640, 360), _color);
        DrawCircle(new Vector2(320, 180), 40, Colors.White);
    }

    public override void _Input(InputEvent e)
    {
        if (e is InputEventMouseButton { Pressed: true } click)
        {
            GD.Print("CLICK ", click.Position);
            // Not Colors.Green, which Godot makes a darker shade on purpose.
            _color = new Color(0, 1, 0);
            QueueRedraw();
        }
    }
}
